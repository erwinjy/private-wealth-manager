import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from sqlalchemy import select, delete
from src.models.entities import (
    Account, Instrument, Position, Snapshot, PositionSnapshot, ImportRecord,
    AuditLog, TransactionEvent, Setting, Reconciliation, Person, now,
    InstrumentIdentityEvidence)
from src.importers.afwealth_parser import parse_afwealth

SUMMARY_FIELDS = ("total_asset", "daily_pnl", "cumulative_pnl", "cash")
POSITION_FIELDS = ("market_value", "quantity", "daily_pnl", "holding_pnl", "return_pct")


def decimal_value(value, *, nonnegative=False):
    if value is None or value == "":
        return None
    if isinstance(value, float):
        raise ValueError("金额请使用十进制字符串")
    try:
        d = Decimal(str(value).strip().replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError("请输入有效数字") from exc
    if not d.is_finite() or abs(d) > Decimal("1e18"):
        raise ValueError("数字非有限或超过范围")
    if nonnegative and d < 0:
        raise ValueError("资产、现金、份额不能为负")
    return d


def valid_day(day):
    result = date.fromisoformat(day)
    if result > date.today():
        raise ValueError("不能录入未来的真实快照")
    return result.isoformat()


def latest_snapshot(session, account_id, day=None, status="VERIFIED"):
    q = select(Snapshot).where(Snapshot.account_id == account_id, Snapshot.verification_status == status)
    if day:
        q = q.where(Snapshot.captured_at <= day)
    return session.scalar(q.order_by(Snapshot.captured_at.desc(), Snapshot.id.desc()).limit(1))


def current_holdings(session, account_id, day=None):
    """Latest evidence per instrument. A complete snapshot is a coverage boundary."""
    q = select(Snapshot).where(Snapshot.account_id == account_id,
                               Snapshot.verification_status.in_(("VERIFIED", "MANUAL_CONFIRMED")))
    if day:
        q = q.where(Snapshot.captured_at <= day)
    snapshots = session.scalars(q.order_by(Snapshot.captured_at.desc(), Snapshot.id.desc())).all()
    found = {}
    complete = False
    for snap in snapshots:
        rows = session.scalars(select(PositionSnapshot).where(PositionSnapshot.snapshot_id == snap.id)).all()
        for row in rows:
            if row.instrument_id not in found:
                found[row.instrument_id] = (row, snap.captured_at)
        if snap.holdings_complete:
            complete = True
            break
    return found, complete


class LedgerService:
    def __init__(self, db):
        self.db = db

    def accounts(self):
        with self.db.session() as s:
            return s.scalars(select(Account).order_by(Account.id)).all()

    def add_account(self, name, platform="蚂蚁财富", institution_type="理财平台",
                    account_type="投资账户", currency="CNY", note=""):
        if not name.strip():
            raise ValueError("账户名称不能为空")
        self.validate_account(platform, institution_type, currency)
        with self.db.session() as s:
            # Accounts are platform carriers owned by an economic Person. Keep
            # the legacy account dialog compatible while ensuring newly-created
            # accounts participate in unified same-owner transfer checks.
            me = s.scalar(select(Person).where(Person.scope == "personal", Person.code == "ME"))
            account = Account(name=name.strip(), platform=platform.strip(), institution_type=institution_type,
                              account_type=account_type, currency=currency, note=note.strip(),
                              owner_id=me.id if me else None)
            s.add(account)
            s.flush()
            s.add(AuditLog(action="CREATE_ACCOUNT", payload=json.dumps({"account_id": account.id})))
            return account.id

    @staticmethod
    def validate_account(platform, institution_type, currency):
        if not platform.strip():
            raise ValueError("请填写银行或平台名称")
        if institution_type not in {"银行", "理财平台", "证券公司", "其他", "待分类"}:
            raise ValueError("请选择有效的机构类型")
        if currency not in {"CNY", "USD", "HKD", "EUR", "JPY", "GBP", "AUD", "CAD", "SGD"}:
            raise ValueError("请选择支持的币种")

    def update_account(self, account_id, name, platform, institution_type, account_type, currency, note=""):
        self.validate_account(platform, institution_type, currency)
        if not name.strip():
            raise ValueError("账户名称不能为空")
        with self.db.session() as s:
            account = s.get(Account, account_id)
            if not account:
                raise ValueError("账户不存在")
            if currency != account.currency and (s.scalar(select(Snapshot.id).where(Snapshot.account_id == account_id).limit(1)) or
                s.scalar(select(TransactionEvent.id).where(TransactionEvent.account_id == account_id).limit(1))):
                raise ValueError("账户已有财务记录，不能直接更改币种；请新建对应币种的账户")
            fields = dict(name=name.strip(), platform=platform.strip(), institution_type=institution_type,
                          account_type=account_type, currency=currency, note=note.strip())
            before = {key: getattr(account, key) for key in fields}
            for key, value in fields.items():
                setattr(account, key, value)
            s.add(AuditLog(action="UPDATE_ACCOUNT", payload=json.dumps(
                {"account_id": account_id, "before": before, "after": fields}, ensure_ascii=False)))

    def settings(self):
        defaults = {"normal_threshold": "0.001", "warning_threshold": "0.005",
                    "amount_threshold": "1000", "ollama_url": "http://127.0.0.1:11434",
                    "ollama_model": "qwen2.5:7b", "ai_enabled": "false",
                    "ocr_enabled": "true", "market_provider": "CSV",
                    "experience_style": "J", "reduce_motion": "false"}
        with self.db.session() as s:
            defaults.update({v.key: v.value for v in s.scalars(select(Setting))})
        return defaults

    def save_settings(self, values):
        for key in ("normal_threshold", "warning_threshold", "amount_threshold"):
            if key in values:
                decimal_value(values[key], nonnegative=True)
        merged = self.settings() | values
        if Decimal(merged["normal_threshold"]) > Decimal(merged["warning_threshold"]):
            raise ValueError("正常阈值不能大于警告阈值")
        from urllib.parse import urlsplit
        url = urlsplit(merged["ollama_url"])
        if url.scheme != "http" or url.hostname not in {"localhost", "127.0.0.1", "::1"} or url.username or url.password:
            raise ValueError("隐私模式仅允许本机 Ollama HTTP 地址")
        with self.db.session() as s:
            for key, value in values.items():
                item = s.get(Setting, key)
                if item:
                    item.value = str(value)
                else:
                    s.add(Setting(key=key, value=str(value)))

    def archive_link(self, raw, account_id, instrument_id=None):
        parsed = parse_afwealth(raw)
        digest = hashlib.sha256(raw.strip().encode()).hexdigest()
        with self.db.session() as s:
            existing = s.scalar(select(ImportRecord).where(ImportRecord.account_id == account_id,
                                                           ImportRecord.source_path_or_hash == digest))
            if instrument_id:
                position = s.scalar(select(Position).where(Position.account_id == account_id,
                                                            Position.instrument_id == instrument_id))
                if not position:
                    raise ValueError("产品不属于当前账户")
                instrument = s.get(Instrument, instrument_id)
                for key, attr in [("portfolioId", "portfolio_id"), ("mainProductId", "main_product_id")]:
                    if parsed[key]:
                        old = getattr(instrument, attr)
                        if old and old != parsed[key]:
                            raise ValueError("产品已关联不同标识，请核对")
                        setattr(instrument, attr, parsed[key])
                s.add(AuditLog(action="LINK_INSTRUMENT", payload=json.dumps(
                    {"instrument_id": instrument_id, "parsed": parsed}, ensure_ascii=False)))
            if not existing:
                s.add(ImportRecord(account_id=account_id, source_type="afwealth",
                    source_path_or_hash=digest, status="ARCHIVED",
                    raw_json=json.dumps({"raw": raw, "parsed": parsed}, ensure_ascii=False)))
        return parsed

    def confirm(self, account_id, day, fields, positions, import_ids=(), complete=False,
                verification_status="VERIFIED"):
        day = valid_day(day)
        normalized = {k: decimal_value(fields.get(k), nonnegative=k in {"total_asset", "cash"})
                      for k in SUMMARY_FIELDS}
        normalized_positions = []
        names = set()
        for raw in positions:
            name = raw.get("name", "").strip()
            if not name or name in names:
                raise ValueError("产品名称不能为空或重复；多张截图请先合并相同产品")
            names.add(name)
            item = {k: decimal_value(raw.get(k), nonnegative=k in {"market_value", "quantity"})
                    for k in POSITION_FIELDS}
            item.update(name=name, code=raw.get("code", "").strip() or None,
                        type=raw.get("type", "未分类").strip() or "未分类")
            normalized_positions.append(item)
        if not any(v is not None for v in normalized.values()) and not positions and not complete:
            raise ValueError("没有可确认的数据")
        if normalized["total_asset"] is not None and normalized["cash"] is not None and normalized["cash"] > normalized["total_asset"]:
            raise ValueError("现金不能超过总资产")
        if verification_status not in {"VERIFIED", "MANUAL_CONFIRMED"}:
            raise ValueError("不支持的快照证据质量")
        with self.db.session() as s:
            if not s.get(Account, account_id):
                raise ValueError("账户不存在")
            for import_id in set(import_ids):
                record = s.get(ImportRecord, import_id)
                if not record or record.account_id != account_id or record.source_type != "screenshot":
                    raise ValueError("导入记录与账户不匹配")
                if record.status == "CONFIRMED":
                    raise ValueError("截图已经确认，不能重复记账")
            previous = latest_snapshot(s, account_id, day)
            # Within-day summary corrections carry forward absent fields only.
            if previous and previous.captured_at == day:
                for key in SUMMARY_FIELDS:
                    if normalized[key] is None:
                        normalized[key] = getattr(previous, key)
            if normalized["total_asset"] is not None and normalized["cash"] is not None and normalized["cash"] > normalized["total_asset"]:
                raise ValueError("合并后现金超过总资产，请同时校准现金余额")
            prior_holdings, _ = current_holdings(s, account_id, day)
            snapshot = Snapshot(account_id=account_id, captured_at=day,
                source="screenshot_confirmed" if import_ids else "manual_confirmed",
                verification_status=verification_status, holdings_complete=complete, **normalized)
            s.add(snapshot)
            s.flush()
            used = []
            for item in normalized_positions:
                instrument = s.scalar(select(Instrument).join(Position).where(
                    Position.account_id == account_id, Instrument.name == item["name"]))
                if not instrument:
                    instrument = Instrument(name=item["name"], code=item["code"], type=item["type"])
                    s.add(instrument)
                    s.flush()
                else:
                    if item["code"] and not instrument.code:
                        instrument.code = item["code"]
                    instrument.type = item["type"]
                if item["code"]:
                    # A user-confirmed snapshot is valid identity evidence, but a
                    # conflicting code never silently overwrites the prior code.
                    available = day + "T00:00:00+08:00"
                    code = item["code"].strip().upper()
                    identity_body = json.dumps({"code": code, "source": "USER_SNAPSHOT",
                        "available_at": available, "valid_until": "9999-12-31T23:59:59+00:00",
                        "verified": True, "symbol_type": "UNKNOWN", "payload": {}},
                        ensure_ascii=False, sort_keys=True, separators=(',', ':'))
                    evidence = s.scalar(select(InstrumentIdentityEvidence).where(
                        InstrumentIdentityEvidence.instrument_id == instrument.id,
                        InstrumentIdentityEvidence.code == code,
                        InstrumentIdentityEvidence.source == "USER_SNAPSHOT",
                        InstrumentIdentityEvidence.available_at == available))
                    if evidence is None:
                        s.add(InstrumentIdentityEvidence(instrument_id=instrument.id, code=code,
                            symbol_type="UNKNOWN", source="USER_SNAPSHOT", available_at=available,
                            valid_until="9999-12-31T23:59:59+00:00", verified=True,
                            payload_digest=hashlib.sha256(identity_body.encode()).hexdigest()))
                used.append(instrument.id)
                prior = prior_holdings.get(instrument.id)
                if prior and prior[1] == day:
                    for key in POSITION_FIELDS:
                        if item[key] is None:
                            item[key] = getattr(prior[0], key)
                position = s.scalar(select(Position).where(Position.account_id == account_id,
                                                           Position.instrument_id == instrument.id))
                if not position:
                    position = Position(account_id=account_id, instrument_id=instrument.id)
                    s.add(position)
                # Unknown quantity stays unknown in new evidence; never silently reuse an old quantity.
                position.quantity = item["quantity"]
                position.updated_at = now()
                s.add(PositionSnapshot(snapshot_id=snapshot.id, instrument_id=instrument.id,
                      confidence="1", **{k: item[k] for k in POSITION_FIELDS}))
            newest_day = s.scalar(select(Snapshot.captured_at).where(
                Snapshot.account_id == account_id, Snapshot.verification_status == "VERIFIED"
            ).order_by(Snapshot.captured_at.desc()).limit(1))
            if complete and day == newest_day:
                stmt = delete(Position).where(Position.account_id == account_id)
                if used:
                    stmt = stmt.where(Position.instrument_id.not_in(used))
                s.execute(stmt)
            audit = {"snapshot_id": snapshot.id, "previous_snapshot_id": previous.id if previous else None,
                     "import_ids": list(import_ids), "confirmed_fields": fields,
                     "confirmed_positions": positions, "complete": complete}
            s.add(AuditLog(action="CONFIRM_SNAPSHOT", payload=json.dumps(audit, ensure_ascii=False, default=str)))
            for import_id in set(import_ids):
                s.get(ImportRecord, import_id).status = "CONFIRMED"
            estimated = latest_snapshot(s, account_id, day, "ESTIMATED")
            if estimated and estimated.captured_at == day and normalized["total_asset"] is not None:
                from src.portfolio.reconciliation import reconcile
                settings = self.settings()
                result = reconcile(normalized["total_asset"], estimated.total_asset,
                    Decimal(settings["normal_threshold"]), Decimal(settings["warning_threshold"]),
                    Decimal(settings["amount_threshold"]))
                s.add(Reconciliation(account_id=account_id, date=day, actual_snapshot_id=snapshot.id,
                    estimated_snapshot_id=estimated.id, actual_value=normalized["total_asset"],
                    estimated_value=estimated.total_asset, difference=result.difference,
                    difference_pct=result.difference_pct, status=result.status, explanation=result.explanation))
            return snapshot.id

    def record_transaction(self, account_id, day, event_type, amount, instrument_id=None, quantity=None):
        day = valid_day(day)
        if event_type not in {"DEPOSIT", "WITHDRAWAL", "BUY", "SELL", "DIVIDEND", "FEE"}:
            raise ValueError("不支持的事件类型")
        amount = decimal_value(amount, nonnegative=True)
        if amount is None or amount <= 0:
            raise ValueError("金额必须大于零")
        # The legacy transaction_events row is retained for UI history, while
        # economic balances are now posted by the unified relationship ledger.
        from src.services.fund_flow import UnifiedLedger
        with self.db.atomic():
            unified_type = "FEE" if event_type == "FEE" else event_type
            unified_id = UnifiedLedger(self.db).account_event(
                "personal", day + "T12:00:00+00:00", account_id, unified_type, amount,
                instrument_id=instrument_id, category="投资费用" if event_type == "FEE" else "其他")
            with self.db.session() as s:
                event = TransactionEvent(account_id=account_id, instrument_id=instrument_id,
                    event_type=event_type, amount=amount, quantity=decimal_value(quantity, nonnegative=True),
                    occurred_at=day, source="unified_ledger", confirmed=True)
                s.add(event)
                s.flush()
                s.add(AuditLog(action="CONFIRM_TRANSACTION", payload=json.dumps({
                    "event_id": event.id, "unified_transaction_id": unified_id})))
                return event.id

    def history(self, account_id):
        with self.db.session() as s:
            rows = s.scalars(select(Snapshot).where(Snapshot.account_id == account_id)
                             .order_by(Snapshot.captured_at, Snapshot.id)).all()
            latest = {}
            for row in rows:
                latest[(row.captured_at, row.verification_status)] = row
            return list(latest.values())
