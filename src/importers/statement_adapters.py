"""Deterministic, provider-specific PDF statement adapters.

Adapters stop at parsed source records.  They never call an LLM, never post a
journal, and reject layouts whose structure or arithmetic cannot be verified.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import re
from pathlib import Path


TZ = "+08:00"
SUPPORTED_CURRENCIES = {"CNY", "USD", "HKD", "EUR", "JPY", "GBP", "AUD", "CAD", "SGD"}


class UnsupportedStatementLayout(ValueError):
    pass


@dataclass(frozen=True)
class ParsedSourceRecord:
    record_key: str
    page: int
    item_index: int
    transaction_datetime: str
    amount: Decimal
    currency: str
    account_alias: str
    source_transaction_type: str
    original_source_nature: str
    original_source_text: str
    confidence: Decimal
    event_type: str = "UNCLASSIFIED"
    merchant: str = "待核对"
    status: str = "PARSED"
    canonical_key: str = ""

    @property
    def raw_text_hash(self):
        return hashlib.sha256(self.original_source_text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class StatementParseResult:
    adapter: str
    adapter_version: str
    provider: str
    source_type: str
    account_alias: str
    page_count: int
    confidence: Decimal
    status: str
    records: tuple[ParsedSourceRecord, ...] = ()
    balance_anchors: tuple[dict, ...] = ()
    diagnostics: tuple[str, ...] = field(default_factory=tuple)


def _money(value, *, allow_zero=False):
    try:
        result = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError) as error:
        raise UnsupportedStatementLayout("statement contains an invalid amount") from error
    if not result.is_finite() or result < 0 or (not allow_zero and result == 0):
        raise UnsupportedStatementLayout("statement contains a non-positive or non-finite amount")
    return result


def _extract_pages(path):
    path = Path(path)
    raw = path.read_bytes()
    if not raw.startswith(b"%PDF-"):
        raise UnsupportedStatementLayout("file does not have a PDF signature")
    try:
        import pypdfium2
    except ImportError as error:
        raise RuntimeError("PDF statement support requires pypdfium2") from error
    try:
        document = pypdfium2.PdfDocument(path)
        pages = tuple(page.get_textpage().get_text_range().replace("\r\n", "\n").replace("\r", "\n")
                      for page in document)
    except Exception as error:
        raise UnsupportedStatementLayout("PDF cannot be opened deterministically") from error
    if not pages:
        raise UnsupportedStatementLayout("PDF has no pages")
    return pages


def _event_type(text, nature=""):
    joined = f"{nature} {text}"
    if re.search(r"余额宝[-－]?(自动|单次)转入|朝朝宝转出", joined):
        return "INTERNAL_TRANSFER"
    if re.search(r"信用卡.*还款|支付宝还款|掌上生活.*还款|财付通还款", joined):
        return "CREDIT_CARD_REPAYMENT"
    if re.search(r"申购扣款|基金.*申购|蚂蚁财富.*买入|黄金.*买入", joined) and "退款" not in joined:
        return "INVESTMENT_BUY"
    if re.search(r"理财赎回|快赎退款|卖出至余额宝", joined):
        return "INVESTMENT_SELL"
    if re.search(r"收益发放|活期.*利息|^利息$", joined):
        return "DIVIDEND"
    if re.search(r"工资", joined) and "报销" not in joined:
        return "INCOME"
    return "UNCLASSIFIED"


def _merchant(text):
    cleaned = re.sub(r"\s+", " ", text).strip()
    return cleaned[:160] or "待核对"


class BocomStatementAdapter:
    name = "BOCOM_PERSONAL_ACCOUNT_DETAILS"
    version = "2026.09-v1"
    provider = "BOCOM"
    source_type = "bank_transaction_statement"

    _row = re.compile(
        r"(?ms)^(?P<serial>\d+)\s+(?P<day>20\d{2}-\d{2}-\d{2})\s+"
        r"(?P<time>\d{2}:\d{2}:\d{2})\s+(?P<kind>.+?)\s+(?P<dc>[CD])\s+"
        r"(?P<amount>[\d,]+\.\d{2})\s+(?P<balance>[\d,]+\.\d{2})\s+"
        r"(?P<body>.*?)(?=^\d+\s+20\d{2}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\s+|^\* \*|^第 \d+ / \d+ 页|\Z)"
    )

    def parse(self, pages, account_alias):
        if not pages[0].startswith("交通银行个人客户交易清单") or "Bocom Personal Account Details" not in pages[0]:
            raise UnsupportedStatementLayout("unsupported BOCOM statement layout/version")
        records = []
        balances = []
        serials = []
        for page_number, text in enumerate(pages, 1):
            for index, match in enumerate(self._row.finditer(text), 1):
                serial = int(match.group("serial"))
                amount = _money(match.group("amount"))
                balance = _money(match.group("balance"), allow_zero=True)
                kind = re.sub(r"\s+", " ", match.group("kind")).strip()
                body = match.group(0).strip()
                nature = "CREDIT" if match.group("dc") == "C" else "DEBIT"
                event = _event_type(kind + " " + match.group("body"), kind)
                records.append(ParsedSourceRecord(
                    record_key=f"serial:{serial}", page=page_number, item_index=index,
                    transaction_datetime=f"{match.group('day')}T{match.group('time')}{TZ}",
                    amount=amount, currency="CNY", account_alias=account_alias,
                    source_transaction_type=kind, original_source_nature=nature,
                    original_source_text=body, confidence=Decimal("1"), event_type=event,
                    merchant=_merchant(match.group("body")),
                    status="PARSED" if event != "UNCLASSIFIED" else "REVIEW_REQUIRED"))
                balances.append((nature, amount, balance))
                serials.append(serial)
        if not records or serials != list(range(1, len(serials) + 1)):
            raise UnsupportedStatementLayout("BOCOM row sequence is incomplete")
        for prior, current in zip(balances, balances[1:]):
            nature, amount, balance = current
            expected = prior[2] + amount if nature == "CREDIT" else prior[2] - amount
            if expected != balance:
                raise UnsupportedStatementLayout("BOCOM running-balance equation failed")
        period = re.search(r"Query Ending Date:\s*(20\d{2}-\d{2}-\d{2}).*?Query Starting Date:\s*(20\d{2}-\d{2}-\d{2})", pages[0])
        if not period:
            raise UnsupportedStatementLayout("BOCOM statement period is missing")
        first_nature, first_amount, first_balance = balances[0]
        opening = first_balance - first_amount if first_nature == "CREDIT" else first_balance + first_amount
        anchors = (
            {"account_id": account_alias, "as_of": period.group(2) + "T00:00:00" + TZ,
             "anchor_type": "OPENING", "amount": opening, "currency": "CNY",
             "quality": "DERIVED_HIGH", "confidence": Decimal("1"),
             "locator": {"page": 1, "field": "derived opening"}, "point_in_time_only": True},
            {"account_id": account_alias, "as_of": period.group(1) + "T23:59:59" + TZ,
             "anchor_type": "CLOSING", "amount": balances[-1][2], "currency": "CNY",
             "quality": "VERIFIED_STATEMENT", "confidence": Decimal("1"),
             "locator": {"page": records[-1].page, "field": "final running balance"},
             "point_in_time_only": True},
        )
        return StatementParseResult(self.name, self.version, self.provider, self.source_type,
                                    account_alias, len(pages), Decimal("1"), "PARSED",
                                    tuple(records), anchors)


class CmbDebitStatementAdapter:
    name = "CMB_TRANSACTION_STATEMENT"
    version = "2026.09-v1"
    provider = "CMB_DEBIT"
    source_type = "bank_transaction_statement"
    _row = re.compile(
        r"(?ms)^(?P<day>20\d{2}-\d{2}-\d{2})\s+(?P<currency>[A-Z]{3})\s+"
        r"(?P<signed>-?[\d,]+\.\d{2})\s+(?P<balance>[\d,]+\.\d{2})\s+"
        r"(?P<body>.*?)(?=^20\d{2}-\d{2}-\d{2}\s+[A-Z]{3}\s+|^—+|\Z)"
    )

    def parse(self, pages, account_alias):
        if "招商银行交易流水" not in pages[0] or "Transaction Statement of China Merchants Bank" not in pages[0]:
            raise UnsupportedStatementLayout("unsupported CMB debit statement layout/version")
        records = []
        balances = []
        sequence = 0
        for page_number, text in enumerate(pages, 1):
            for index, match in enumerate(self._row.finditer(text), 1):
                sequence += 1
                signed = Decimal(match.group("signed").replace(",", ""))
                amount = abs(signed)
                if amount == 0:
                    raise UnsupportedStatementLayout("CMB debit row has zero amount")
                balance = _money(match.group("balance"), allow_zero=True)
                currency = match.group("currency")
                if currency not in SUPPORTED_CURRENCIES:
                    raise UnsupportedStatementLayout("unsupported CMB debit currency")
                body = match.group("body").strip()
                kind = re.sub(r"\s+", " ", body).strip().split(" ", 1)[0]
                nature = "CREDIT" if signed > 0 else "DEBIT"
                event = _event_type(body, kind)
                records.append(ParsedSourceRecord(
                    record_key=f"row:{sequence}", page=page_number, item_index=index,
                    transaction_datetime=f"{match.group('day')}T12:00:00{TZ}",
                    amount=amount, currency=currency, account_alias=account_alias,
                    source_transaction_type=kind, original_source_nature=nature,
                    original_source_text=match.group(0).strip(), confidence=Decimal("0.99"),
                    event_type=event, merchant=_merchant(body),
                    status="PARSED" if event != "UNCLASSIFIED" else "REVIEW_REQUIRED"))
                balances.append((signed, balance))
        if not records:
            raise UnsupportedStatementLayout("CMB debit statement contains no deterministic rows")
        for prior, current in zip(balances, balances[1:]):
            if prior[1] + current[0] != current[1]:
                raise UnsupportedStatementLayout("CMB debit running-balance equation failed")
        period = re.search(r"(20\d{2}-\d{2}-\d{2})\s+--\s+(20\d{2}-\d{2}-\d{2})", pages[0])
        if not period:
            raise UnsupportedStatementLayout("CMB debit statement period is missing")
        opening = balances[0][1] - balances[0][0]
        anchors = (
            {"account_id": account_alias, "as_of": period.group(1) + "T00:00:00" + TZ,
             "anchor_type": "OPENING", "amount": opening, "currency": "CNY",
             "quality": "DERIVED_HIGH", "confidence": Decimal("1"),
             "locator": {"page": 1, "field": "derived opening"}, "point_in_time_only": True},
            {"account_id": account_alias, "as_of": period.group(2) + "T23:59:59" + TZ,
             "anchor_type": "CLOSING", "amount": balances[-1][1], "currency": "CNY",
             "quality": "VERIFIED_STATEMENT", "confidence": Decimal("1"),
             "locator": {"page": records[-1].page, "field": "final running balance"},
             "point_in_time_only": True},
        )
        return StatementParseResult(self.name, self.version, self.provider, self.source_type,
                                    account_alias, len(pages), Decimal("0.99"), "PARSED",
                                    tuple(records), anchors)


class AlipayCertificateAdapter:
    name = "ALIPAY_OFFICIAL_TRANSACTION_CERTIFICATE"
    version = "2026.09-v1"
    provider = "ALIPAY"
    source_type = "payment_platform_statement"
    _timestamp = re.compile(r"(?P<day>20\d{2}-\d{2}-\d{2})\s+(?P<time>\d{2}:\d{2}:\d{2})")
    _amount_order = re.compile(r"(?P<amount>\d[\d,]*\.\d{2})\s+(?P<order>\d{16,})")
    _nature = re.compile(r"(?:^|\n)\s*(不计\s*收支|收入|支出)(?=\s|\n)")

    def parse(self, pages, account_alias):
        if "支付宝支付科技有限公司 交易流水证明" not in pages[0] or "特别提示" not in pages[-1]:
            raise UnsupportedStatementLayout("unsupported Alipay certificate layout/version")
        records = []
        expected_rows = 0
        sequence = 0
        for page_number, page_text in enumerate(pages, 1):
            text = page_text.replace("\ufffe", " ")
            nature_matches = list(self._nature.finditer(text))
            expected_rows += len(nature_matches)
            for row_index, nature_match in enumerate(nature_matches):
                end = nature_matches[row_index + 1].start() if row_index + 1 < len(nature_matches) else len(text)
                chunk = text[nature_match.start():end]
                amount_matches = list(self._amount_order.finditer(chunk))
                if not amount_matches:
                    raise UnsupportedStatementLayout(
                        f"Alipay page {page_number} row cannot be delimited deterministically")
                sequence += 1
                nature = re.sub(r"\s+", "", nature_match.group(1))
                amount_match = amount_matches[-1]
                timestamps = [item for item in self._timestamp.finditer(chunk)
                              if item.start() > amount_match.end()]
                if not timestamps:
                    raise UnsupportedStatementLayout(
                        f"Alipay page {page_number} row has no post-order transaction time")
                match = timestamps[-1]
                amount = _money(amount_match.group("amount"), allow_zero=True)
                order = amount_match.group("order")
                local_nature_end = nature_match.end() - nature_match.start()
                source_type = _merchant(chunk[local_nature_end:amount_match.start()])
                event = _event_type(source_type, nature) if amount > 0 else "UNCLASSIFIED"
                records.append(ParsedSourceRecord(
                    record_key=f"page:{page_number}:item:{sequence}",
                    page=page_number, item_index=sequence,
                    transaction_datetime=f"{match.group('day')}T{match.group('time')}{TZ}",
                    amount=amount, currency="CNY", account_alias=account_alias,
                    source_transaction_type=source_type,
                    original_source_nature=nature,
                    original_source_text=chunk.strip(), confidence=Decimal("0.98"),
                    event_type=event, merchant=source_type,
                    status="PARSED" if event != "UNCLASSIFIED" else "REVIEW_REQUIRED",
                    canonical_key=f"trade:{order}:{match.group('day')}T{match.group('time')}"))
        if not records or len(records) != expected_rows:
            raise UnsupportedStatementLayout("Alipay certificate row count is incomplete")
        diagnostics = ("BALANCE_EVIDENCE_GAP: certificate has no opening/running/closing balance",)
        return StatementParseResult(self.name, self.version, self.provider, self.source_type,
                                    account_alias, len(pages), Decimal("0.98"),
                                    "BALANCE_EVIDENCE_GAP", tuple(records), diagnostics=diagnostics)


class CmbCreditCardStatementAdapter:
    name = "CMB_CREDIT_CARD_MONTHLY_STATEMENT"
    version = "2026.09-v1"
    provider = "CMB_CREDIT_CARD"
    source_type = "credit_card_statement"
    _row = re.compile(
        r"^\s*(?P<day1>\d{2}/\d{2})(?:\s+(?P<day2>\d{2}/\d{2}))?\s+"
        r"(?P<description>.+?)\s+(?P<amount>-?\d[\d,]*\.\d{2})\s+"
        r"(?P<card>\d{4})(?:\s+[-\d,]+\.\d{2}(?:\([A-Z]{2}\))?)?\s*$")
    _sections = {"还款", "分期", "费用", "退款", "消费", "其他"}

    def parse(self, pages, account_alias):
        first = pages[0]
        if "招商银行信用卡对账单" not in "\n".join(pages) or "New Balance" not in first:
            raise UnsupportedStatementLayout("unsupported CMB credit-card statement layout/version")
        statement_match = re.search(r"账单日\s+(20\d{2}年\d{2}月\d{2}日)", first)
        new_balance_match = re.search(r"本期应还金额\s+¥\s*([\d,]+\.\d{2})", first)
        if not statement_match or not new_balance_match:
            raise UnsupportedStatementLayout("CMB credit-card statement anchors are missing")
        statement_day = statement_match.group(1)
        statement_date = date(int(statement_day[:4]), int(statement_day[5:7]), int(statement_day[8:10]))
        new_balance = _money(new_balance_match.group(1), allow_zero=True)
        joined = "\n".join(pages)
        summary_start = joined.rfind("New Balance =")
        summary_values = (re.findall(r"¥\s*([\d,]+\.\d{2})", joined[summary_start:])[:6]
                          if summary_start >= 0 else [])
        if len(summary_values) != 6:
            raise UnsupportedStatementLayout("CMB credit-card statement equation is missing")
        new, previous, payments, charges, adjustments, interest = [
            _money(value, allow_zero=True) for value in summary_values]
        if previous - payments + charges - adjustments + interest != new or new != new_balance:
            raise UnsupportedStatementLayout("CMB credit-card statement equation failed")
        section = None
        records = []
        sequence = 0
        for page_number, text in enumerate(pages, 1):
            for line in text.splitlines():
                clean = line.strip()
                if clean in self._sections:
                    section = clean
                    continue
                match = self._row.match(line)
                if not match or section is None:
                    continue
                signed = Decimal(match.group("amount").replace(",", ""))
                if signed == 0:
                    continue
                sequence += 1
                mmdd = match.group("day2") or match.group("day1")
                month, day_number = map(int, mmdd.split("/"))
                year = statement_date.year - 1 if month > statement_date.month else statement_date.year
                occurred = date(year, month, day_number).isoformat() + "T12:00:00" + TZ
                description = match.group("description").strip()
                event = {
                    "还款": "CREDIT_CARD_REPAYMENT", "退款": "REFUND",
                    "消费": "CREDIT_CARD_PURCHASE",
                }.get(section, "UNCLASSIFIED")
                status = "PARSED" if event != "UNCLASSIFIED" else "REVIEW_REQUIRED"
                records.append(ParsedSourceRecord(
                    record_key=f"row:{sequence}:{match.group('card')}", page=page_number,
                    item_index=sequence, transaction_datetime=occurred, amount=abs(signed),
                    currency="CNY", account_alias=account_alias,
                    source_transaction_type=section,
                    original_source_nature=section,
                    original_source_text=line.strip(), confidence=Decimal("0.99"),
                    event_type=event, merchant=description, status=status))
        if not records:
            raise UnsupportedStatementLayout("CMB credit-card statement has no detail rows")
        anchor = {
            "account_id": account_alias, "as_of": statement_date.isoformat() + "T23:59:59" + TZ,
            "anchor_type": "STATEMENT_LIABILITY", "amount": new_balance,
            "currency": "CNY", "quality": "VERIFIED_STATEMENT",
            "confidence": Decimal("1"), "locator": {"page": 1, "field": "New Balance"},
            "point_in_time_only": True,
        }
        return StatementParseResult(self.name, self.version, self.provider, self.source_type,
                                    account_alias, len(pages), Decimal("0.99"), "PARSED",
                                    tuple(records), (anchor,))


class BocScanStatementAdapter:
    name = "BOC_SCAN_STATEMENT"
    version = "SCAN-v1"
    provider = "BOC"
    source_type = "bank_transaction_statement_scan"

    def parse(self, pages, account_alias):
        if any(text.strip() for text in pages):
            raise UnsupportedStatementLayout("BOC scan adapter received an unsupported text layout")
        return StatementParseResult(
            self.name, self.version, self.provider, self.source_type, account_alias,
            len(pages), Decimal("0"), "REVIEW_REQUIRED", (), diagnostics=(
                "SCAN_ONLY: deterministic text extraction unavailable",
                "Human-reviewed structured extraction and explicit confirmation are required",
            ))


ADAPTERS = {
    "BOCOM": BocomStatementAdapter(),
    "CMB_DEBIT": CmbDebitStatementAdapter(),
    "ALIPAY": AlipayCertificateAdapter(),
    "CMB_CREDIT_CARD": CmbCreditCardStatementAdapter(),
    "BOC_SCAN": BocScanStatementAdapter(),
}


def parse_statement_pdf(path, *, account_alias="", adapter_hint=None):
    pages = _extract_pages(path)
    name = Path(path).name
    hint = adapter_hint
    if hint is None:
        sample = "\n".join((pages[0], pages[-1]))
        if "交通银行个人客户交易清单" in sample:
            hint = "BOCOM"
        elif "招商银行交易流水" in sample:
            hint = "CMB_DEBIT"
        elif "支付宝支付科技有限公司 交易流水证明" in sample:
            hint = "ALIPAY"
        elif "招商银行信用卡对账单" in sample:
            hint = "CMB_CREDIT_CARD"
        elif not any(text.strip() for text in pages) and ("中国" in name or "BOC" in name.upper()):
            hint = "BOC_SCAN"
        else:
            raise UnsupportedStatementLayout("unsupported PDF provider/layout; adapter hint required")
    if hint not in ADAPTERS:
        raise UnsupportedStatementLayout("unknown statement adapter")
    defaults = {
        "BOCOM": "BOCOM_DEBIT_0293", "CMB_DEBIT": "CMB_DEBIT_7545",
        "ALIPAY": "ALIPAY_REVIEW_REQUIRED",
        "CMB_CREDIT_CARD": "CMB_CC_COMBINED_6398_8102", "BOC_SCAN": "BOC_DEBIT_2402",
    }
    return ADAPTERS[hint].parse(pages, account_alias or defaults[hint])
