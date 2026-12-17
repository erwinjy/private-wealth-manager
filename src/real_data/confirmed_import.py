"""Private RD source-evidence import. No candidate is a financial fact.

The sanitized CSV is itself the retained source. Original-file SHA values are
provenance references, not a claim that the unavailable original PDFs were parsed.
"""
from __future__ import annotations

from collections import Counter
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from src.models.entities import (Account, AuditLog, Person, RDAccountMapping,
                                 RDSourceCandidate, RDSourceTimeZoneConfirmation, RawEventEvidence,
                                 StatementSourceEvidence)
from src.services.general_ledger import canonical_json


ECONOMIC_CLASSES = frozenset({
    "EXPENSE", "INCOME", "REFUND", "INTERNAL_TRANSFER", "CREDIT_CARD_CHARGE",
    "CREDIT_CARD_REPAYMENT", "INVESTMENT_PURCHASE", "INVESTMENT_REDEMPTION",
    "WEALTH_MANAGEMENT_SUBSCRIPTION", "WEALTH_MANAGEMENT_REDEMPTION",
    "BROKER_TRANSFER", "CASH_WITHDRAWAL", "INTEREST", "FEE",
    "CORROBORATING_EVIDENCE", "UNKNOWN",
})
HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
CURRENCIES = frozenset({"CNY", "USD", "HKD", "EUR", "JPY", "GBP", "AUD", "CAD", "SGD"})
ACCOUNT_TYPES = frozenset({"BANK_CASH", "CREDIT_CARD_LIABILITY", "PAYMENT_WALLET"})


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest().upper()


def _money(value: str) -> Decimal:
    if not isinstance(value, str):
        raise ValueError("RD financial value must be a decimal string")
    try:
        parsed = Decimal(value.strip().replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError("invalid RD decimal") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ValueError("RD amount must be finite and nonnegative")
    return parsed


def _rows(source: Path) -> list[dict[str, str]]:
    if source.is_symlink() or not source.is_file():
        raise ValueError("RD source must be a local regular file")
    with source.open("r", encoding="utf-8-sig", newline="") as stream:
        result = list(csv.DictReader(stream))
    if not result or len(result) > 100_000:
        raise ValueError("invalid RD source row count")
    return result


def _temporal_precision(raw: str) -> str:
    raw = raw.strip()
    if re.fullmatch(r"\d{4}-\d{2}\|post:\d{2}/\d{2}", raw):
        return "MONTH"
    if re.fullmatch(r"\d{4}-\d{2}", raw):
        return "MONTH"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return "DAY"
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return "UNKNOWN"
    if parsed.tzinfo is None:
        return "SECOND_LOCAL_UNZONED"
    return "INSTANT_AWARE"


def classify(row: dict[str, str], *, account_type: str,
             relationship_flags: set[str]) -> tuple[str, str]:
    """Conservative multi-field candidate classification, never a posting rule."""
    category = row["category_raw"].strip()
    direction = row["direction"].strip()
    provider = row["source_system"].strip()
    description = row["description"].strip()
    payment = row["payment_method_alias"].strip()
    if "CROSS_SOURCE_AMBIGUITY" in relationship_flags or "SOURCE_ID_CONFLICT" in relationship_flags:
        return "UNKNOWN", "ISOLATED_CONFLICT"
    if "RELATION_REQUIRES_FORMAL_REVIEW" in relationship_flags:
        return "CORROBORATING_EVIDENCE", "RELATION_REVIEW_REQUIRED"
    if (provider.startswith("BANK_") and account_type == "BANK_CASH"
            and category == "利息" and direction == "INFLOW" and description):
        return "INTEREST", "SOURCE_ONLY_CLASSIFIED"
    if provider == "ALIPAY" and category == "退款" and direction == "INFLOW":
        return "REFUND", "ORIGINAL_EVENT_LINK_REQUIRED"
    if provider == "CREDIT_CARD_CMB" and account_type == "CREDIT_CARD_LIABILITY":
        if direction == "CARD_CHARGE_OR_DEBIT":
            return "CREDIT_CARD_CHARGE", "FUNDING_LINK_REQUIRED"
        if direction == "CARD_CREDIT_OR_REPAYMENT":
            return "UNKNOWN", "REPAYMENT_OR_REFUND_LINK_REQUIRED"
    if provider == "ALIPAY" and direction == "NEUTRAL_OR_TRANSFER" and category == "投资理财":
        return "UNKNOWN", "INVESTMENT_CONVERSION_REVIEW_REQUIRED"
    if (provider == "ALIPAY" and account_type == "PAYMENT_WALLET"
            and direction == "OUTFLOW" and category in {"消费", "餐饮美食", "日用百货"}
            and payment):
        return "EXPENSE", "FUNDING_SOURCE_REVIEW_REQUIRED"
    return "UNKNOWN", "ECONOMIC_CLASSIFICATION_REQUIRED"


class RDSourceEvidenceImporter:
    """Household-scoped account/evidence writer; never calls GeneralLedger.post."""

    def __init__(self, db, *, authorized_scope: str):
        if not authorized_scope or not authorized_scope.strip():
            raise ValueError("authorized household scope is required")
        self.db = db
        self.authorized_scope = authorized_scope

    def confirm_source_timezone(self, *, scope: str, source_file_sha256: str,
                                confirmation_sha256: str, timezone_name: str,
                                expected_local_event_count: int, actor: str,
                                evidence_reference: str, recorded_at: str) -> dict:
        """Record a separate user-confirmed clock interpretation, never rewrite source.

        This is knowledge about local clock notation, not economic confirmation.
        It cannot clear a candidate's review_required or post to the ledger.
        """
        if scope != self.authorized_scope or not all(HEX64.fullmatch(x) for x in (
                source_file_sha256, confirmation_sha256)):
            raise ValueError("timezone confirmation scope or identity mismatch")
        if timezone_name != "Asia/Shanghai" or not actor.strip() or not evidence_reference.strip():
            raise ValueError("explicit supported timezone, actor and evidence are required")
        stamp = datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("timezone confirmation recorded_at must be aware")
        normalized_stamp = stamp.astimezone(timezone.utc).isoformat()
        source_sha = source_file_sha256.upper()
        confirmation_sha = confirmation_sha256.upper()
        with self.db.atomic():
            with self.db.session() as session:
                source = session.scalar(select(StatementSourceEvidence).where(
                    StatementSourceEvidence.scope == scope,
                    StatementSourceEvidence.source_file_sha256 == source_sha))
                if source is None:
                    raise ValueError("source evidence must exist before timezone confirmation")
                local = session.scalars(select(RDSourceCandidate).join(
                    RawEventEvidence, RDSourceCandidate.raw_event_id == RawEventEvidence.id).where(
                    RDSourceCandidate.scope == scope,
                    RawEventEvidence.source_evidence_id == source.id,
                    RDSourceCandidate.date_precision == "SECOND_LOCAL_UNZONED")).all()
                valid = all(c.source_system.startswith("BANK_") or c.source_system in {
                    "ALIPAY", "CREDIT_CARD_CMB"} for c in local)
                if not valid or len(local) != expected_local_event_count or not local:
                    raise ValueError("confirmed local-clock source count or system mismatch")
                prior = session.scalar(select(RDSourceTimeZoneConfirmation).where(
                    RDSourceTimeZoneConfirmation.scope == scope,
                    RDSourceTimeZoneConfirmation.source_file_sha256 == source_sha))
                if prior is not None:
                    if (prior.confirmation_sha256 != confirmation_sha or
                            prior.timezone_name != timezone_name or
                            prior.local_event_count != len(local) or
                            prior.actor != actor or prior.evidence_reference != evidence_reference):
                        raise ValueError("conflicting timezone confirmation")
                    return {"status": "IDEMPOTENT_REPLAY", "local_event_count": len(local),
                            "financial_truth_writes": 0}
                systems = sorted({c.source_system for c in local})
                session.add(RDSourceTimeZoneConfirmation(
                    scope=scope, source_file_sha256=source_sha,
                    confirmation_sha256=confirmation_sha, timezone_name=timezone_name,
                    applicable_source_systems=canonical_json(systems),
                    local_event_count=len(local), actor=actor,
                    evidence_reference=evidence_reference, recorded_at=normalized_stamp))
                return {"status": "TIMEZONE_KNOWLEDGE_RECORDED",
                        "local_event_count": len(local), "financial_truth_writes": 0}

    def resolve_local_candidate_time(self, candidate_id: int, *,
                                     knowledge_as_of: str | None = None) -> str | None:
        """Derived instant; returns None when knowledge/evidence is insufficient."""
        cutoff = None
        if knowledge_as_of is not None:
            cutoff = datetime.fromisoformat(knowledge_as_of.replace("Z", "+00:00"))
            if cutoff.tzinfo is None or cutoff.utcoffset() is None:
                raise ValueError("knowledge cutoff must be timezone-aware")
        with self.db.session() as session:
            candidate = session.get(RDSourceCandidate, candidate_id)
            if candidate is None or candidate.scope != self.authorized_scope:
                raise ValueError("candidate missing or outside authorized scope")
            if candidate.date_precision != "SECOND_LOCAL_UNZONED":
                return None
            raw = session.get(RawEventEvidence, candidate.raw_event_id)
            source = session.get(StatementSourceEvidence, raw.source_evidence_id)
            confirmation = session.scalar(select(RDSourceTimeZoneConfirmation).where(
                RDSourceTimeZoneConfirmation.scope == candidate.scope,
                RDSourceTimeZoneConfirmation.source_file_sha256 == source.source_file_sha256))
            if confirmation is None or candidate.source_system not in json.loads(
                    confirmation.applicable_source_systems):
                return None
            if cutoff is not None and datetime.fromisoformat(
                    confirmation.recorded_at) > cutoff.astimezone(timezone.utc):
                return None
            local_clock = datetime.fromisoformat(raw.transaction_datetime)
            if local_clock.tzinfo is not None:
                raise ValueError("raw local-clock evidence changed")
            return local_clock.replace(tzinfo=ZoneInfo(confirmation.timezone_name)).isoformat()

    def import_source(self, source_path: str | Path, *, scope: str, expected_source_sha256: str,
                      decision_sha256: str, account_proposals: list[dict[str, str]],
                      relationship_flags: dict[int, set[str]], recorded_at: str,
                      import_run_id: str, household_decision_confirmed: bool,
                      date_resolutions: dict[int, tuple[str, str]] | None = None) -> dict:
        if not household_decision_confirmed or scope != self.authorized_scope:
            raise ValueError("confirmed household decision and scope are required")
        if not HEX64.fullmatch(expected_source_sha256) or not HEX64.fullmatch(decision_sha256):
            raise ValueError("source and decision SHA256 are required")
        knowledge = datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
        if knowledge.tzinfo is None or knowledge.utcoffset() is None:
            raise ValueError("recorded_at must be timezone-aware")
        knowledge_iso = knowledge.astimezone(timezone.utc).isoformat()
        if not import_run_id.strip():
            raise ValueError("import run ID is required")
        source = Path(source_path).resolve(strict=True)
        source_digest = _sha(source.read_bytes())
        if source_digest != expected_source_sha256.upper():
            raise ValueError("RD source SHA256 mismatch")
        rows = _rows(source)
        aliases = {item["source_alias"] for item in account_proposals}
        if len(aliases) != len(account_proposals) or not aliases:
            raise ValueError("account aliases must be unique and nonempty")
        if aliases != {row["account_alias"] for row in rows}:
            raise ValueError("every source alias requires an exact account proposal")
        for item in account_proposals:
            if item["proposed_account_type"] not in ACCOUNT_TYPES:
                raise ValueError("unsupported account type")
        if any(number < 2 or number > len(rows) + 1 for number in relationship_flags):
            raise ValueError("relationship row outside source")
        date_resolutions = date_resolutions or {}
        if any(number < 2 or number > len(rows) + 1 for number in date_resolutions):
            raise ValueError("date resolution row outside source")
        counts: Counter[str] = Counter()
        with self.db.atomic():
            with self.db.session() as session:
                prior = session.scalar(select(StatementSourceEvidence).where(
                    StatementSourceEvidence.scope == scope,
                    StatementSourceEvidence.source_file_sha256 == source_digest))
                if prior:
                    if prior.source_id != "RD_SANITIZED:" + decision_sha256.upper():
                        raise ValueError("RD source reused under different decision")
                    # import_run_id is only provenance for the original attempt.
                    # Identity is the scoped file hash and confirmed decision.
                    existing = session.execute(select(
                        RawEventEvidence.record_key, RawEventEvidence.raw_text_hash,
                        RawEventEvidence.account_alias,
                        RDSourceCandidate.source_row_fingerprint,
                        RDSourceCandidate.source_account_id,
                    ).select_from(RawEventEvidence).outerjoin(
                        RDSourceCandidate,
                        (RDSourceCandidate.raw_event_id == RawEventEvidence.id) &
                        (RDSourceCandidate.scope == scope),
                    ).where(RawEventEvidence.source_evidence_id == prior.id)).all()
                    mapping = {entry.source_alias_hash: entry.account_id for entry in
                               session.scalars(select(RDAccountMapping).where(
                                   RDAccountMapping.scope == scope,
                                   RDAccountMapping.decision_sha256 == decision_sha256.upper()))}
                    expected = {}
                    for number, row in enumerate(rows, start=2):
                        fingerprint = _sha(canonical_json(row).encode("utf-8"))
                        expected[f"row:{number}:{fingerprint}"] = (
                            fingerprint, row["account_alias"],
                            mapping.get(_sha(row["account_alias"].encode("utf-8"))))
                    if (len(existing) != len(rows) or len(mapping) < len(aliases)
                            or set(row.record_key for row in existing) != set(expected)
                            or any((row.raw_text_hash, row.account_alias,
                                    row.source_account_id) != expected[row.record_key]
                                   or row.source_row_fingerprint != row.raw_text_hash
                                   for row in existing)):
                        raise ValueError("partial RD evidence import detected")
                    return {"status": "IDEMPOTENT_REPLAY", "source_evidence_id": prior.id,
                            "source_rows": len(rows), "financial_truth_writes": 0}
                household = session.scalar(select(Person).where(
                    Person.scope == scope, Person.code == "RD_HOUSEHOLD"))
                if household is None:
                    household = Person(scope=scope, code="RD_HOUSEHOLD",
                                       display_name="当前家庭账套", kind="HOUSEHOLD")
                    session.add(household)
                    session.flush()
                mapping: dict[str, Account] = {}
                proposal_by_alias = {item["source_alias"]: item for item in account_proposals}
                for alias in sorted(aliases):
                    item = proposal_by_alias[alias]
                    alias_hash = _sha(alias.encode("utf-8"))
                    old = session.scalar(select(RDAccountMapping).where(
                        RDAccountMapping.scope == scope,
                        RDAccountMapping.source_alias_hash == alias_hash))
                    if old:
                        if old.decision_sha256 != decision_sha256.upper():
                            raise ValueError("account mapping decision conflict")
                        account = session.get(Account, old.account_id)
                        if account is None or account.owner_id != household.id:
                            raise ValueError("account household mapping contradiction")
                    else:
                        source_rows = [row for row in rows if row["account_alias"] == alias]
                        systems = sorted({row["source_system"] for row in source_rows})
                        currencies = {row["currency"] for row in source_rows if row["currency"]}
                        currency = next(iter(currencies)) if len(currencies) == 1 else "UNKNOWN"
                        account = Account(name=alias, alias=alias,
                                          platform="/".join(systems),
                                          institution_type=item["proposed_account_type"],
                                          account_type=item["proposed_account_type"],
                                          owner_id=household.id, currency=currency,
                                          last4=None, note="RD pseudonymous account")
                        session.add(account)
                        session.flush()
                        session.add(RDAccountMapping(
                            scope=scope, source_alias_hash=alias_hash,
                            account_id=account.id, decision_sha256=decision_sha256.upper(),
                            source_reference="RD_USER_DECISIONS_RESOLVED.csv:ACCOUNT_OWNERSHIP_GROUP",
                            recorded_at=knowledge_iso))
                    mapping[alias] = account
                source_evidence = StatementSourceEvidence(
                    scope=scope, source_id="RD_SANITIZED:" + decision_sha256.upper(),
                    original_filename=source.name, provider="RD_PRIVATE_PILOT",
                    source_type="SANITIZED_CSV", account_alias="MULTI_ACCOUNT",
                    source_file_sha256=source_digest, adapter="rd-private-sanitized-csv",
                    adapter_version="1", page_count=0,
                    parsing_confidence=Decimal("1"), status="SOURCE_EVIDENCE_ONLY",
                    ingestion_timestamp=knowledge_iso)
                session.add(source_evidence)
                session.flush()
                for number, row in enumerate(rows, start=2):
                    normalized = canonical_json(row)
                    fingerprint = _sha(normalized.encode("utf-8"))
                    amount = _money(row["amount"])
                    currency = row["currency"].strip().upper()
                    if currency not in CURRENCIES or not HEX64.fullmatch(row["source_file_sha256"]):
                        raise ValueError("invalid RD currency or original source reference")
                    confidence = _money(row["extraction_confidence"])
                    if confidence > 1:
                        raise ValueError("invalid RD extraction confidence")
                    source_precision = _temporal_precision(row["event_time"])
                    resolved_event, precision = date_resolutions.get(
                        number, (row["event_time"], source_precision))
                    if number in date_resolutions and (
                        source_precision != "MONTH" or precision != "DAY"
                        or _temporal_precision(resolved_event) != "DAY"):
                        raise ValueError("invalid documented date resolution")
                    if precision == "UNKNOWN":
                        raise ValueError("invalid RD source event time")
                    flags = relationship_flags.get(number, set())
                    economic_class, reconciliation = classify(
                        row, account_type=proposal_by_alias[row["account_alias"]]["proposed_account_type"],
                        relationship_flags=flags)
                    if row["review_required"].strip().lower() in {"true", "1", "yes"}:
                        reconciliation = "SOURCE_REVIEW_REQUIRED"
                    if precision == "MONTH":
                        reconciliation = "MONTH_PRECISION_REVIEW_REQUIRED"
                    elif precision != "INSTANT_AWARE" and reconciliation == "SOURCE_ONLY_CLASSIFIED":
                        reconciliation = "TIME_PRECISION_REVIEW_REQUIRED"
                    if confidence < Decimal("0.95"):
                        reconciliation = "LOW_CONFIDENCE_REVIEW_REQUIRED"
                    locator = {"csv_row": number,
                               "original_file_sha256": row["source_file_sha256"].upper(),
                               "row_fingerprint": fingerprint,
                               "source_date_precision": source_precision,
                               "candidate_date_precision": precision}
                    raw = RawEventEvidence(
                        source_evidence_id=source_evidence.id,
                        source_id=source_evidence.source_id,
                        source_file_sha256=source_digest,
                        record_key=f"row:{number}:{fingerprint}",
                        source_locator=canonical_json(locator), raw_text_hash=fingerprint,
                        original_source_text=normalized,
                        original_source_nature=row["direction_raw"] or row["direction"],
                        transaction_datetime=row["event_time"], amount=amount,
                        currency=currency, account_alias=row["account_alias"],
                        source_transaction_type=row["category_raw"],
                        confidence=confidence, canonical_transaction_id=None,
                        status="SOURCE_EVIDENCE_ONLY", ingestion_timestamp=knowledge_iso)
                    session.add(raw)
                    session.flush()
                    annotation = RDSourceCandidate(
                        scope=scope, raw_event_id=raw.id,
                        source_account_id=mapping[row["account_alias"]].id,
                        source_system=row["source_system"],
                        source_row_fingerprint=fingerprint,
                        hashed_external_id=row["external_id_hash"],
                        event_time=resolved_event, date_precision=precision,
                        amount=amount, currency=currency,
                        source_direction=row["direction"],
                        normalized_json=canonical_json({
                            "posting_date": row["posting_date"],
                            "category_raw": row["category_raw"],
                            "payment_method_alias": row["payment_method_alias"],
                            "merchant_order_hash": row["merchant_order_hash"]}),
                        extraction_confidence=confidence,
                        review_required=(precision != "INSTANT_AWARE" or
                                         reconciliation.endswith("REVIEW_REQUIRED") or
                                         reconciliation == "ISOLATED_CONFLICT" or
                                         economic_class == "UNKNOWN"),
                        reconciliation_state=reconciliation,
                        economic_classification=economic_class,
                        provenance_json=canonical_json({
                            "sanitized_source_sha256": source_digest,
                            "original_source_file_sha256": row["source_file_sha256"].upper(),
                            "decision_sha256": decision_sha256.upper(),
                            "relation_flags": sorted(flags),
                            "source_row": number,
                            "source_event_time": row["event_time"],
                            "date_resolution_applied": number in date_resolutions}),
                        recorded_at=knowledge_iso, knowledge_as_of=knowledge_iso,
                        import_run_id=import_run_id)
                    session.add(annotation)
                    counts[economic_class] += 1
                    counts["REVIEW_REQUIRED" if annotation.review_required else "SOURCE_ONLY"] += 1
                session.add(AuditLog(action="RD_PRIVATE_SOURCE_IMPORT", payload=canonical_json({
                    "source_evidence_id": source_evidence.id,
                    "source_sha256": source_digest, "decision_sha256": decision_sha256.upper(),
                    "scope": scope, "row_count": len(rows), "account_count": len(mapping),
                    "import_run_id": import_run_id, "financial_truth_writes": 0})))
                return {"status": "SOURCE_EVIDENCE_IMPORTED", "source_evidence_id": source_evidence.id,
                        "source_rows": len(rows), "account_mappings": len(mapping),
                        "classification_counts": dict(counts), "financial_truth_writes": 0}
