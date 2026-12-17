"""S11 adapters reuse existing source, flow, snapshot and decision evidence.

Analytical reviews are user knowledge, not accounting facts. They are recorded
in the existing decision/audit stores; no valuation, source, ledger or position
is created or updated here. Reviewed completeness never promotes quality.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation

from sqlalchemy import select, text

from src.api.errors import idempotency_conflict
from src.application.services.s04_services import _scope, _day_cutoff
from src.investment.analysis import instant, period_returns
from src.models.entities import (Account, AuditLog, CanonicalTransaction,
    DecisionEvent, DecisionRecord, FundFlowRelation, Person, PortfolioValuation,
    PositionSnapshot, Setting, Snapshot, StatementSourceEvidence, MarketEvidence, TransactionSource, Instrument,
    JournalEntry, JournalLine)
from src.portfolio.financial_math import xirr


def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def fingerprint(payload):
    return hashlib.sha256(canonical(payload).encode()).hexdigest()


def ids(values):
    if not values or len(values) > 200 or len(set(values)) != len(values) or any(type(v) is not int or v <= 0 for v in values):
        raise ValueError("1..200 distinct positive evidence IDs required")
    return values


def relation_account(relation, side):
    """Read the frozen typed relation or legacy imported-ledger bridge."""
    value = getattr(relation, "from_account_id" if side == "from" else "to_account_id")
    if value is not None:
        return value
    try:
        metadata = json.loads(relation.metadata_json)
        code = metadata.get("legacy_credit" if side == "from" else "legacy_debit")
        prefix = "ASSET:account:"
        return int(code[len(prefix):]) if isinstance(code,str) and code.startswith(prefix) and code[len(prefix):].isdigit() else None
    except (TypeError,ValueError,AttributeError):
        return None


def principal_consistent(relation, transaction):
    """A relation is provenance, not an alternative monetary authority."""
    from src.investment.analysis import money
    try:
        principal = money(transaction.amount, "canonical principal")
        derived = money(relation.amount, "relation principal")
        return principal > 0 and derived == principal and relation.currency == transaction.currency
    except (ValueError, TypeError, InvalidOperation):
        return False


def journal_principals_consistent(session, flows, known=None):
    """Bounded batch read of frozen journal facts; never repair contradictions."""
    if not flows:
        return True
    transaction_ids = [t.id for _, t in flows]
    entries = list(session.scalars(select(JournalEntry).where(
        JournalEntry.transaction_id.in_(transaction_ids)).limit(201)))
    by_transaction = {e.transaction_id: e for e in entries}
    if len(entries) != len(flows) or len(by_transaction) != len(flows):
        return False
    lines = list(session.scalars(select(JournalLine).where(
        JournalLine.entry_id.in_([e.id for e in entries])).order_by(JournalLine.id).limit(1001)))
    if len(lines) > 1000:
        return False
    by_entry = {}
    for line in lines:
        by_entry.setdefault(line.entry_id, []).append(line)
    from src.investment.analysis import money
    try:
        for relation, transaction in flows:
            entry = by_transaction[transaction.id]
            if (not principal_consistent(relation, transaction) or entry.currency != transaction.currency or
                instant(entry.effective_at) != instant(transaction.effective_at) or
                (known and instant(entry.posted_at) > instant(known))):
                return False
            debit = credit = Decimal("0")
            expected_from = relation_account(relation, "from")
            expected_to = relation_account(relation, "to")
            from_credit = to_debit = Decimal("0")
            for line in by_entry.get(entry.id, []):
                dr, cr = money(line.debit, "journal debit"), money(line.credit, "journal credit")
                if dr < 0 or cr < 0 or (dr and cr):
                    return False
                debit += dr; credit += cr
                if line.account_code == f"ASSET:account:{expected_from}":
                    from_credit += cr - dr
                if line.account_code == f"ASSET:account:{expected_to}":
                    to_debit += dr - cr
            if debit != credit or debit != transaction.amount:
                return False
            if expected_from is not None and from_credit != transaction.amount:
                return False
            if expected_to is not None and to_debit != transaction.amount:
                return False
    except (ValueError, TypeError, InvalidOperation):
        return False
    return True


class S11EvidenceService:
    def __init__(self, db):
        self.db = db

    def _period_inputs(self, session, scope, opening_id, closing_id, account_ids,
                       source_ids, recorded_at):
        ids(account_ids); ids(source_ids)
        known = instant(recorded_at) if recorded_at is not None else None
        values = list(session.scalars(select(PortfolioValuation).where(
            PortfolioValuation.scope == scope,
            PortfolioValuation.id.in_(ids([opening_id, closing_id]))).limit(3)))
        indexed = {v.id: v for v in values}
        if len(indexed) != 2:
            raise LookupError("valuation evidence unavailable")
        opening, closing = indexed[opening_id], indexed[closing_id]
        start, end = _day_cutoff(opening.as_of), _day_cutoff(closing.as_of)
        if len(opening.as_of) == 10:
            start = opening.as_of + "T00:00:00+00:00"
        if len(closing.as_of) == 10:
            end = closing.as_of + "T00:00:00+00:00"
        if (instant(start) >= instant(end) or (known and instant(end) > known) or
            opening.total is None or closing.total is None or
            opening.currency != closing.currency or opening.method_version != closing.method_version or
            (known and any(instant(v.created_at) > known for v in values))):
            raise ValueError("incompatible or future valuation evidence")
        accounts = list(session.scalars(select(Account).join(Person, Account.owner_id == Person.id)
            .where(Person.scope == scope, Account.id.in_(account_ids)).limit(201)))
        if {a.id for a in accounts} != set(account_ids):
            raise LookupError("owned account evidence unavailable")
        if any(a.currency != opening.currency for a in accounts):
            raise ValueError("account/valuation currency reconciliation gap")
        sources = list(session.scalars(select(StatementSourceEvidence).where(
            StatementSourceEvidence.scope == scope,
            StatementSourceEvidence.id.in_(source_ids)).limit(201)))
        if len(sources) != len(source_ids) or any((known and instant(s.ingestion_timestamp) > known) or
                s.status not in {"VERIFIED", "VERIFIED_STATEMENT", "MANUAL_CONFIRMED"} for s in sources):
            raise LookupError("source evidence unavailable at knowledge cutoff")
        query = select(FundFlowRelation, CanonicalTransaction).join(CanonicalTransaction,
            FundFlowRelation.transaction_id == CanonicalTransaction.id).where(
                CanonicalTransaction.scope == scope,
                CanonicalTransaction.effective_at > start,
                CanonicalTransaction.effective_at <= end,
                (FundFlowRelation.from_account_id.in_(account_ids) |
                 FundFlowRelation.to_account_id.in_(account_ids) |
                 FundFlowRelation.metadata_json.contains('"legacy_debit"') |
                 FundFlowRelation.metadata_json.contains('"legacy_credit"')))
        if recorded_at is not None:
            query = query.where(CanonicalTransaction.recorded_at <= recorded_at,
                                FundFlowRelation.created_at <= recorded_at)
        flows = session.execute(query.order_by(FundFlowRelation.id).limit(201)).all()
        if len(flows) > 200:
            raise ValueError("review period exceeds bounded flow window")
        resolved = []
        for relation, transaction in flows:
            from_id, to_id = relation_account(relation,"from"), relation_account(relation,"to")
            if ('"legacy_debit"' in relation.metadata_json or '"legacy_credit"' in relation.metadata_json) and (from_id is None or to_id is None):
                raise ValueError("legacy flow account evidence is incomplete")
            if from_id in account_ids or to_id in account_ids:
                resolved.append((relation,transaction))
        flows = resolved
        if any(not principal_consistent(r,t) or t.status not in {"CONFIRMED", "VERIFIED"} or r.status != "VERIFIED" or
               r.confidence != Decimal("1") or r.currency != opening.currency for r, t in flows):
            raise ValueError("unconfirmed or incompatible flow evidence")
        if not journal_principals_consistent(session, flows, recorded_at):
            raise ValueError("flow journal/canonical reconciliation contradiction")
        return opening, closing, start, end, flows

    def confirm_period_review(self, *, scope, opening_id, closing_id, account_ids,
                              source_ids, actor, reason, recorded_at,
                              confirmed, idempotency_key):
        scope = _scope(scope)
        recorded_at = instant(recorded_at).isoformat()
        if confirmed is not True or not all(str(v).strip() for v in (actor, reason, idempotency_key)):
            raise ValueError("explicit actor, reason, confirmation and idempotency required")
        body = dict(scope=scope, purpose="S11_PERIOD_REVIEW_V1", opening_id=opening_id,
                    closing_id=closing_id, account_ids=sorted(ids(account_ids)),
                    source_ids=sorted(ids(source_ids)), actor=actor, reason=reason,
                    recorded_at=recorded_at, confirmed=True)
        digest = fingerprint(body)
        key = "s11:review:" + fingerprint({"scope": scope, "key": idempotency_key})
        with self.db.atomic() as session:
            if session.bind.dialect.name == "sqlite" and not session.info.get("pwm_atomic"):
                session.execute(text("BEGIN IMMEDIATE"))
            elif session.bind.dialect.name == "postgresql":
                lock = int(hashlib.sha256(key.encode()).hexdigest()[:15], 16)
                session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
            old = session.get(Setting, key)
            if old:
                receipt = json.loads(old.value)
                if receipt["payload_hash"] != digest:
                    raise idempotency_conflict("analytical review key belongs to a different payload")
                return {"review_id": receipt["review_id"], "replayed": True,
                        "status": "MANUAL_CONFIRMED", "accounting_authority": False}
            opening, closing, start, end, flows = self._period_inputs(session, scope,
                opening_id, closing_id, account_ids, source_ids, recorded_at)
            body.update(start_at=start, end_at=end, flow_ids=[r.id for r, _ in flows],
                        quality="MANUAL_CONFIRMED", flow_complete=True)
            payload = canonical(body)
            review = DecisionRecord(as_of=end, payload=payload,
                digest=hashlib.sha256(payload.encode()).hexdigest())
            session.add(review); session.flush()
            session.add(AuditLog(action="S11_ANALYTICAL_PERIOD_REVIEW",
                                 payload=canonical({"review_id": review.id, "digest": review.digest,
                                                    "scope": scope, "actor": actor, "reason": reason})))
            session.add(Setting(key=key, value=canonical({"review_id": review.id, "payload_hash": digest})))
            return {"review_id": review.id, "replayed": False,
                    "status": "MANUAL_CONFIRMED", "accounting_authority": False}

    def reviewed_returns(self, *, scope, review_id, economic_as_of, knowledge_as_of=None):
        scope = _scope(scope)
        economic = _day_cutoff(economic_as_of)
        with self.db.session() as session:
            review = session.get(DecisionRecord, review_id)
            if not review or hashlib.sha256(review.payload.encode()).hexdigest() != review.digest:
                raise LookupError("review unavailable")
            body = json.loads(review.payload)
            if body.get("scope") != scope or body.get("purpose") != "S11_PERIOD_REVIEW_V1":
                raise LookupError("review unavailable")
            knowledge_time = max(instant(review.created_at), instant(body["recorded_at"]))
            if instant(body["end_at"]) > instant(economic) or (knowledge_as_of and
                knowledge_time > instant(_day_cutoff(knowledge_as_of))):
                raise LookupError("review unavailable at requested cutoff")
            opening, closing, start, end, flows = self._period_inputs(session, scope,
                body["opening_id"], body["closing_id"], body["account_ids"], body["source_ids"],
                _day_cutoff(knowledge_as_of) if knowledge_as_of else None)
            if body["flow_ids"] != [r.id for r, _ in flows]:
                raise ValueError("reviewed flow evidence changed")
            if any(v.status not in {"VERIFIED", "VERIFIED_STATEMENT", "MANUAL_CONFIRMED"} for v in (opening, closing)):
                return {"review_id": review.id, "scope": scope,
                    "calculation": {"status": "INSUFFICIENT_EVIDENCE", "twr": None, "mwr": None,
                                    "periods": [], "reason": "VALUATION_QUALITY_GAP"},
                    "economic_as_of": economic_as_of, "knowledge_as_of": knowledge_as_of,
                    "source_ids": body["source_ids"], "flow_ids": body["flow_ids"],
                    "recorded_at": body["recorded_at"], "created_at": review.created_at,
                    "accounting_authority": False}
            accounts = set(body["account_ids"])
            cashflows = [(start[:10], -opening.total)]
            external = Decimal("0")
            boundary_only = True
            for relation, transaction in flows:
                inside_from, inside_to = relation_account(relation,"from") in accounts, relation_account(relation,"to") in accounts
                amount = transaction.amount if inside_to and not inside_from else -transaction.amount if inside_from and not inside_to else Decimal("0")
                external += amount
                if amount:
                    cashflows.append((transaction.effective_at[:10], -amount))
                    boundary_only = boundary_only and instant(transaction.effective_at) == instant(end)
            cashflows.append((end[:10], closing.total))
            mwr = xirr(cashflows, complete=True)
            if boundary_only:
                try:
                    calculation = period_returns([dict(start_at=start, end_at=end,
                        recorded_at=knowledge_time.isoformat(), opening_value=opening.total,
                        closing_value=closing.total, external_flow=external,
                        source_id=f"decision:{review.id}", quality="MANUAL_CONFIRMED")],
                        economic_as_of=economic, knowledge_as_of=knowledge_as_of)
                except ValueError:
                    calculation = {"status": "REVIEW_REQUIRED", "twr": None, "mwr": None,
                                   "periods": [], "reason": "VALUATION_CONTRADICTION"}
            else:
                calculation = {"status": "PARTIAL", "twr": None, "mwr": None,
                    "periods": [], "reason": "FLOW_BOUNDARY_VALUATION_REQUIRED"}
            if opening.total > 0 and closing.total >= 0:
                calculation.update(mwr=mwr["value"], mwr_reason=mwr["reason"])
            return {"review_id": review.id, "scope": scope, "calculation": calculation,
                    "economic_as_of": economic_as_of, "knowledge_as_of": knowledge_as_of,
                    "source_ids": body["source_ids"], "flow_ids": body["flow_ids"],
                    "recorded_at": body["recorded_at"], "created_at": review.created_at,
                    "accounting_authority": False}

    def snapshot_transition(self, *, scope, prior_snapshot_id, current_snapshot_id,
                            instrument_id, economic_as_of, knowledge_as_of=None):
        scope = _scope(scope)
        cutoff = instant(_day_cutoff(economic_as_of))
        with self.db.session() as session:
            rows = list(session.scalars(select(Snapshot).join(Account, Snapshot.account_id == Account.id)
                .join(Person, Account.owner_id == Person.id).where(Person.scope == scope,
                    Snapshot.id.in_(ids([prior_snapshot_id, current_snapshot_id]))).limit(3)))
            by_id = {row.id: row for row in rows}
            if len(by_id) != 2:
                raise LookupError("snapshot unavailable")
            prior, current = by_id[prior_snapshot_id], by_id[current_snapshot_id]
            if (prior.account_id != current.account_id or instant(prior.captured_at) >= instant(current.captured_at)
                or instant(current.captured_at) > cutoff or (knowledge_as_of and any(
                    instant(row.created_at) > instant(_day_cutoff(knowledge_as_of)) for row in rows))):
                raise ValueError("incompatible snapshot interval")
            positions = list(session.scalars(select(PositionSnapshot).where(
                PositionSnapshot.snapshot_id.in_([prior.id, current.id]),
                PositionSnapshot.instrument_id == instrument_id).limit(3)))
            indexed = {p.snapshot_id: p for p in positions}
            # Absence means zero only when an explicitly complete snapshot says so.
            usable = all(s.holdings_complete is True and s.verification_status in
                         {"VERIFIED", "VERIFIED_STATEMENT"} for s in rows)
            try:
                usable = usable and all(Decimal(p.confidence) == Decimal("1") for p in positions)
            except (InvalidOperation, TypeError, ValueError):
                usable = False
            values = [(indexed[s.id].quantity if s.id in indexed else Decimal("0")) for s in (prior, current)]
            if not usable or any(v is None or v < 0 for v in values):
                action, status = "REVIEW", "REVIEW_REQUIRED"
            else:
                old, new = values
                action = "ENTER" if old == 0 < new else "EXIT" if old > 0 == new else "ADD" if new > old else "REDUCE" if new < old else "REVIEW"
                status = "EVIDENCE_ONLY"
            return {"scope": scope, "instrument_id": instrument_id,
                    "prior_snapshot_id": prior.id, "current_snapshot_id": current.id,
                    "action": action, "status": status,
                    "quantity_before": str(values[0]) if usable and values[0] is not None else None,
                    "quantity_after": str(values[1]) if usable and values[1] is not None else None,
                    "effective_at": current.captured_at, "recorded_at": current.created_at,
                    "accounting_authority": False, "meaning": "OBSERVED_HOLDING_TRANSITION_NOT_TRADE_INFERENCE"}

    def benchmark_evidence(self, *, scope, review_id, start_quote_id, end_quote_id,
                           economic_as_of, knowledge_as_of=None):
        result = self.reviewed_returns(scope=scope, review_id=review_id,
            economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of)
        with self.db.session() as session:
            review = session.get(DecisionRecord, review_id)
            body = json.loads(review.payload)
            opening = session.get(PortfolioValuation, body["opening_id"])
            quotes = list(session.scalars(select(MarketEvidence).where(
                MarketEvidence.id.in_(ids([start_quote_id, end_quote_id]))).limit(3)))
        by_id = {q.id: q for q in quotes}
        if len(by_id) != 2:
            raise LookupError("benchmark evidence unavailable")
        start, end = by_id[start_quote_id], by_id[end_quote_id]
        if (start.symbol != end.symbol or start.currency != end.currency or
            start.kind != "EOD" or end.kind != "EOD" or
            instant(start.observed_at) != instant(body["start_at"]) or
            instant(end.observed_at) != instant(body["end_at"]) or
            (knowledge_as_of and any(instant(q.retrieved_at) > instant(_day_cutoff(knowledge_as_of)) for q in quotes))):
            raise ValueError("benchmark evidence must match the complete portfolio period and knowledge cutoff")
        if (opening is None or start.currency != opening.currency or
            any(q.verification_status not in {"VERIFIED", "VERIFIED_STATEMENT", "ESTIMATED", "MANUAL_CONFIRMED"} for q in quotes)):
            return {"scope": result["scope"], "benchmark_return": None, "active_return": None,
                "status": "INSUFFICIENT_EVIDENCE", "source_ids": [str(q.id) for q in quotes],
                "source_validation": "BENCHMARK_QUALITY_OR_CURRENCY_GAP", "accounting_authority": False,
                "start_at": body["start_at"], "end_at": body["end_at"],
                "economic_as_of": economic_as_of, "knowledge_as_of": knowledge_as_of}
        if result["calculation"]["twr"] is None:
            return {"scope": result["scope"], "benchmark_return": None, "active_return": None,
                "status": "INSUFFICIENT_EVIDENCE", "source_ids": [str(q.id) for q in quotes],
                "source_validation": "PORTFOLIO_RETURN_UNAVAILABLE", "accounting_authority": False,
                "start_at": body["start_at"], "end_at": body["end_at"],
                "economic_as_of": economic_as_of, "knowledge_as_of": knowledge_as_of}
        from src.investment.analysis import benchmark_difference
        comparison = benchmark_difference(portfolio_return=result["calculation"]["twr"],
            benchmark_start=start.price, benchmark_end=end.price,
            source_ids=[f"market:{start.id}:{start.digest}", f"market:{end.id}:{end.digest}"],
            source_quality="PARTIAL")  # manual completeness remains below verified
        return {"scope": result["scope"], **comparison, "source_validation": "STORED_DATED_EVIDENCE",
                "start_at": body["start_at"], "end_at": body["end_at"],
                "recorded_at": max(review.created_at, start.retrieved_at, end.retrieved_at),
                "economic_as_of": economic_as_of, "knowledge_as_of": knowledge_as_of}

    def append_decision_event(self, *, scope, decision_id, kind, payload, effective_at,
                              recorded_at, actor, reason, idempotency_key):
        scope = _scope(scope)
        effective_at, recorded_at = instant(effective_at).isoformat(), instant(recorded_at).isoformat()
        if kind not in {"USER_FEEDBACK", "OUTCOME_REVIEW"} or not all(str(v).strip() for v in (actor, reason, idempotency_key)):
            raise ValueError("explicit decision governance required")
        if instant(effective_at) > instant(recorded_at) or not isinstance(payload, dict) or not payload:
            raise ValueError("valid dated decision evidence required")
        body = {"effective_at": effective_at, "recorded_at": recorded_at,
                "actor": actor, "reason": reason, "evidence": payload}
        key = "s11:event:" + fingerprint({"scope": scope, "key": idempotency_key})
        digest = fingerprint({"decision_id": decision_id, "kind": kind, "body": body})
        with self.db.atomic() as session:
            if session.bind.dialect.name == "sqlite" and not session.info.get("pwm_atomic"):
                session.execute(text("BEGIN IMMEDIATE"))
            elif session.bind.dialect.name == "postgresql":
                session.execute(text("SELECT pg_advisory_xact_lock(:key)"),
                    {"key": int(hashlib.sha256(key.encode()).hexdigest()[:15], 16)})
            row = session.get(DecisionRecord, decision_id)
            if not row or hashlib.sha256(row.payload.encode()).hexdigest() != row.digest:
                raise LookupError("decision unavailable")
            record = json.loads(row.payload)
            context = record.get("context") if isinstance(record, dict) else None
            declared = record.get("scope") if isinstance(record, dict) else None
            if (declared or (context.get("scope") if isinstance(context, dict) else None)) != scope:
                raise LookupError("decision unavailable")
            if instant(row.as_of) > instant(effective_at) or instant(row.created_at) > instant(recorded_at):
                raise ValueError("decision event precedes decision evidence")
            prior = session.get(Setting, key)
            if prior:
                receipt = json.loads(prior.value)
                if receipt["digest"] != digest:
                    raise idempotency_conflict("decision event replay conflict")
                return {"event_id": receipt["event_id"], "replayed": True, "accounting_authority": False}
            event = DecisionEvent(decision_id=decision_id, kind=kind, payload=canonical(body))
            session.add(event); session.flush()
            session.add(AuditLog(action="S11_DECISION_EVIDENCE",
                payload=canonical({"scope": scope, "decision_id": decision_id, "event_id": event.id,
                                   "digest": digest, "actor": actor, "reason": reason})))
            session.add(Setting(key=key, value=canonical({"digest": digest, "event_id": event.id})))
            return {"event_id": event.id, "replayed": False, "accounting_authority": False}

    def realized_trade(self, *, scope, buy_relation_id, sell_relation_id,
                       economic_as_of, knowledge_as_of=None, lot_review_id=None):
        scope = _scope(scope)
        cutoff = _day_cutoff(economic_as_of)
        known = _day_cutoff(knowledge_as_of) if knowledge_as_of else None
        with self.db.session() as session:
            query = select(FundFlowRelation, CanonicalTransaction).join(CanonicalTransaction,
                FundFlowRelation.transaction_id == CanonicalTransaction.id).where(
                    CanonicalTransaction.scope == scope, FundFlowRelation.id.in_(ids([buy_relation_id, sell_relation_id])),
                    CanonicalTransaction.effective_at <= cutoff)
            if known:
                query = query.where(CanonicalTransaction.recorded_at <= known, FundFlowRelation.created_at <= known)
            rows = session.execute(query.limit(3)).all()
            by_id = {r.id: (r,t) for r,t in rows}
            if len(by_id) != 2:
                raise LookupError("trade evidence unavailable")
            buy, bt = by_id[buy_relation_id]; sell, st = by_id[sell_relation_id]
            account = session.scalar(select(Account).join(Person, Account.owner_id == Person.id)
                .where(Person.scope == scope, Account.id == relation_account(buy,"to")).limit(1))
            sources = list(session.scalars(select(TransactionSource).where(TransactionSource.scope == scope,
                TransactionSource.transaction_id.in_([bt.id, st.id])).order_by(TransactionSource.id).limit(201)))
            lot_review = session.get(DecisionRecord, lot_review_id) if lot_review_id is not None else None
            journal_consistent = journal_principals_consistent(session, rows, known)
            if lot_review_id is not None and (not lot_review or hashlib.sha256(lot_review.payload.encode()).hexdigest() != lot_review.digest):
                raise LookupError("lot review unavailable")
        refs = [f"source:{s.id}:{s.payload_hash}" for s in sources if not known or instant(s.received_at) <= instant(known)]
        result = {"scope": scope, "realized": None, "unrealized": None,
            "status": "INSUFFICIENT_EVIDENCE", "source_ids": refs, "source_validation": "FULL_LOT_EVIDENCE_REQUIRED",
            "tax_liability": None, "accounting_authority": False}
        try:
            bmeta, smeta = json.loads(buy.metadata_json), json.loads(sell.metadata_json)
            if lot_review is not None:
                body = json.loads(lot_review.payload)
                if (body.get("scope") != scope or body.get("purpose") != "S11_LOT_REVIEW_V1" or
                    body.get("buy_relation_id") != buy_relation_id or body.get("sell_relation_id") != sell_relation_id):
                    raise LookupError("lot review unavailable")
                if known and max(instant(lot_review.created_at),instant(body["recorded_at"])) > instant(known):
                    raise LookupError("lot review unavailable at knowledge cutoff")
                bmeta = smeta = {"instrument_id":body["instrument_id"],"quantity":body["quantity"],
                                 "full_lot":True,"fees_included":True}
            from src.investment.analysis import money, pnl
            bqty, sqty = money(bmeta.get("quantity"), "quantity"), money(smeta.get("quantity"), "quantity")
            valid = (journal_consistent and principal_consistent(buy,bt) and principal_consistent(sell,st) and
                     buy.relation_type == bt.event_type == "INVESTMENT_BUY" and
                     sell.relation_type == st.event_type == "INVESTMENT_SELL" and
                     bt.status in {"CONFIRMED", "VERIFIED"} and st.status in {"CONFIRMED", "VERIFIED"} and buy.status == sell.status == "VERIFIED" and
                     account is not None and account.currency == bt.currency and relation_account(buy,"to") == relation_account(sell,"from") and
                     buy.confidence == sell.confidence == Decimal("1") and buy.currency == sell.currency and
                     instant(bt.effective_at) < instant(st.effective_at) and bqty == sqty and bqty > 0 and
                     bmeta.get("instrument_id") and bmeta["instrument_id"] == smeta.get("instrument_id") and
                     bmeta.get("full_lot") is True and smeta.get("full_lot") is True and
                     bmeta.get("fees_included") is True and smeta.get("fees_included") is True and
                     len(sources) <= 200 and {s.transaction_id for s in sources if not known or instant(s.received_at) <= instant(known)} == {bt.id, st.id})
            if valid:
                result.update(pnl(proceeds=st.amount, cost_basis=bt.amount, source_ids=refs, quality="REVIEW_REQUIRED"),
                    source_validation="CONFIRMED_FULL_LOT_PRINCIPAL_FACTS_TAX_JURISDICTION_UNKNOWN")
        except (ValueError, TypeError, AttributeError):
            pass  # insufficient lot evidence is an explicit result, not a synthetic basis
        return result

    def confirm_lot_review(self, *, scope, buy_relation_id, sell_relation_id, instrument_id,
                           quantity, source_ids, actor, reason, recorded_at, confirmed,
                           full_lot, fees_included, idempotency_key):
        scope = _scope(scope)
        from src.investment.analysis import money
        quantity = money(quantity,"quantity")
        recorded_at = instant(recorded_at).isoformat()
        if (quantity <= 0 or confirmed is not True or full_lot is not True or fees_included is not True or
            not all(str(v).strip() for v in (actor,reason,idempotency_key))):
            raise ValueError("explicit full-lot and fees-inclusive evidence review required")
        body=dict(scope=scope,purpose="S11_LOT_REVIEW_V1",buy_relation_id=buy_relation_id,
            sell_relation_id=sell_relation_id,instrument_id=instrument_id,quantity=str(quantity),
            source_ids=sorted(ids(source_ids)),actor=actor,reason=reason,recorded_at=recorded_at,
            quality="MANUAL_CONFIRMED",confirmed=True,full_lot=True,fees_included=True)
        digest=fingerprint(body);key="s11:lot:"+fingerprint({"scope":scope,"key":idempotency_key})
        with self.db.atomic() as session:
            if session.bind.dialect.name == "sqlite" and not session.info.get("pwm_atomic"):
                session.execute(text("BEGIN IMMEDIATE"))
            elif session.bind.dialect.name == "postgresql":
                session.execute(text("SELECT pg_advisory_xact_lock(:key)"),
                    {"key":int(hashlib.sha256(key.encode()).hexdigest()[:15],16)})
            old=session.get(Setting,key)
            if old:
                receipt=json.loads(old.value)
                if receipt["digest"] != digest:raise idempotency_conflict("lot review replay conflict")
                return {"review_id":receipt["review_id"],"replayed":True,"status":"MANUAL_CONFIRMED","accounting_authority":False}
            rows=session.execute(select(FundFlowRelation,CanonicalTransaction).join(CanonicalTransaction,
                FundFlowRelation.transaction_id == CanonicalTransaction.id).where(CanonicalTransaction.scope == scope,
                FundFlowRelation.id.in_(ids([buy_relation_id,sell_relation_id]))).limit(3)).all()
            by_id={r.id:(r,t) for r,t in rows}
            if len(by_id) != 2 or session.get(Instrument,instrument_id) is None:raise LookupError("lot objects unavailable")
            buy,bt=by_id[buy_relation_id];sell,st=by_id[sell_relation_id]
            if not journal_principals_consistent(session, rows, recorded_at):
                raise ValueError("lot journal/canonical reconciliation contradiction")
            owned=session.scalar(select(Account).join(Person,Account.owner_id == Person.id)
                .where(Person.scope == scope,Account.id == relation_account(buy,"to")).limit(1))
            if (not principal_consistent(buy,bt) or not principal_consistent(sell,st) or
                owned is None or owned.currency != bt.currency or relation_account(sell,"from") != owned.id or buy.relation_type != "INVESTMENT_BUY" or
                sell.relation_type != "INVESTMENT_SELL" or bt.status not in {"CONFIRMED", "VERIFIED"} or st.status not in {"CONFIRMED", "VERIFIED"} or
                instant(bt.effective_at) >= instant(st.effective_at) or
                any(instant(t.recorded_at)>instant(recorded_at) or instant(r.created_at)>instant(recorded_at) for r,t in rows)):
                raise ValueError("confirmed owned dated lot events required")
            sources=list(session.scalars(select(TransactionSource).where(TransactionSource.id.in_(source_ids),
                TransactionSource.scope == scope,TransactionSource.transaction_id.in_([bt.id,st.id]),
                TransactionSource.received_at <= recorded_at).limit(201)))
            if len(sources) != len(source_ids) or {s.transaction_id for s in sources} != {bt.id,st.id}:
                raise LookupError("buy and sale source evidence required")
            payload=canonical(body)
            review=DecisionRecord(as_of=st.effective_at,payload=payload,digest=hashlib.sha256(payload.encode()).hexdigest())
            session.add(review);session.flush()
            session.add(AuditLog(action="S11_LOT_EVIDENCE_REVIEW",payload=canonical({"scope":scope,
                "actor":actor,"reason":reason,"review_id":review.id,"digest":review.digest})))
            session.add(Setting(key=key,value=canonical({"digest":digest,"review_id":review.id})))
            return {"review_id":review.id,"replayed":False,"status":"MANUAL_CONFIRMED","accounting_authority":False}
