"""Conversation-driven corrections with an immutable proposal/audit trail.

The model or UI may search and prepare proposals. Only :meth:`confirm` posts a
balanced correcting event, and the original transaction/journal is never
updated or deleted.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json

from sqlalchemy import func, select

from src.models.entities import (
    Account, AuditLog, CanonicalTransaction, CorrectionEvent, CorrectionMemory,
    CorrectionProposal, FundFlowRelation, JournalEntry, JournalLine, Person,
    Payable, PayableSettlement, Receivable, ReceivableSettlement, TransactionGroup, TransactionSource,
    TransactionSplit,
)
from src.services.general_ledger import GeneralLedger, canonical_json, recorded_timestamp
from src.services.ledger import decimal_value
from src.services.obligation_reconciliation import full_reversal_decision


STATES = {
    "IDLE", "SEARCHING_TRANSACTION", "MULTIPLE_CANDIDATES", "PROPOSAL_READY",
    "USER_EDITING", "VALIDATING", "READY_TO_CONFIRM", "APPLYING", "APPLIED",
    "FAILED", "REVIEW_REQUIRED", "DRAFT",
}


class TargetStateConflict(ValueError):
    """A durable proposal no longer targets the economic state it previewed."""

    def __init__(self, message="correction target changed after proposal creation",
                 *, expected=None, current=None):
        super().__init__(message)
        self.expected = expected
        self.current = current
EXPENSE_EVENTS = {
    "CASH_EXPENSE", "CARD_EXPENSE", "EXPENSE", "CREDIT_CARD_PURCHASE", "FEE",
    "SPLIT_EXPENSE",
}


def _positive(value):
    result = decimal_value(value, nonnegative=True)
    if result is None or result <= 0:
        raise ValueError("金额必须大于零")
    return result


def _aware(value):
    parsed = datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        raise ValueError("时间必须包含时区")
    return parsed.astimezone(timezone.utc).isoformat()


class CorrectionService:
    SEARCH_PAGE_LIMIT = 200

    def __init__(self, db):
        self.db = db
        self.ledger = GeneralLedger(db)

    def _event(self, session, proposal_id, state, action, actor="SYSTEM", payload=None, *,
               effective_at=None, recorded_at=None, temporal_quality="EXPLICIT_BITEMPORAL"):
        if state not in STATES:
            raise ValueError("无效的纠错状态")
        effective_time = _aware(effective_at) if effective_at is not None else None
        session.add(CorrectionEvent(
            proposal_id=proposal_id, state=state, action=action, actor=actor,
            payload_json=canonical_json(payload or {}), effective_at=effective_time,
            recorded_at=recorded_timestamp(recorded_at), temporal_quality=temporal_quality))

    def state(self, proposal_id):
        with self.db.session() as session:
            row = session.scalar(select(CorrectionEvent).where(
                CorrectionEvent.proposal_id == proposal_id).order_by(
                CorrectionEvent.id.desc()).limit(1))
            return row.state if row else "IDLE"

    def timeline(self, proposal_id):
        with self.db.session() as session:
            return [{"state": row.state, "action": row.action, "actor": row.actor,
                     "payload": json.loads(row.payload_json),
                     "effective_at": row.effective_at, "recorded_at": row.recorded_at,
                     "temporal_quality": row.temporal_quality, "created_at": row.created_at}
                    for row in session.scalars(select(CorrectionEvent).where(
                        CorrectionEvent.proposal_id == proposal_id).order_by(CorrectionEvent.id))]

    @staticmethod
    def _expense_category(session, transaction_id):
        line = session.scalar(select(JournalLine).join(JournalEntry).where(
            JournalEntry.transaction_id == transaction_id,
            JournalLine.account_code.like("EXPENSE:%")).order_by(JournalLine.id).limit(1))
        return line.account_code.split(":", 1)[1] if line else "消费"

    @staticmethod
    def _account_hint(session, transaction_id):
        relation = session.scalar(select(FundFlowRelation).where(
            FundFlowRelation.transaction_id == transaction_id).order_by(FundFlowRelation.id).limit(1))
        if relation:
            return relation.from_account_id or relation.to_account_id
        line = session.scalar(select(JournalLine).join(JournalEntry).where(
            JournalEntry.transaction_id == transaction_id,
            JournalLine.account_code.like("ASSET:account:%")).order_by(JournalLine.id).limit(1))
        if line:
            try:
                return int(line.account_code.rsplit(":", 1)[1])
            except ValueError:
                return None
        return None

    def search_transactions(self, scope="personal", *, amount=None, merchant=None, day=None,
                            transaction_id=None, limit=SEARCH_PAGE_LIMIT, offset=0):
        """Return one bounded candidate page without guessing the economic identity."""
        if not isinstance(limit, int) or not 1 <= limit <= self.SEARCH_PAGE_LIMIT:
            raise ValueError("search limit must be between 1 and 200")
        if not isinstance(offset, int) or offset < 0:
            raise ValueError("search offset must be nonnegative")
        with self.db.session() as session:
            query = select(CanonicalTransaction).where(
                CanonicalTransaction.scope == scope,
                CanonicalTransaction.event_type.in_(EXPENSE_EVENTS))
            if amount is not None:
                query = query.where(CanonicalTransaction.amount == _positive(amount))
            if merchant:
                query = query.where(CanonicalTransaction.merchant.contains(str(merchant).strip()))
            if day:
                query = query.where(CanonicalTransaction.occurred_at.startswith(str(day)[:10]))
            if transaction_id is not None:
                query = query.where(CanonicalTransaction.id == int(transaction_id))
            rows = session.scalars(query.order_by(
                CanonicalTransaction.occurred_at.desc(), CanonicalTransaction.id.desc())
                .limit(limit).offset(offset)).all()
            result = []
            for row in rows:
                sources = session.scalars(select(TransactionSource).where(
                    TransactionSource.transaction_id == row.id).order_by(TransactionSource.id)).all()
                account_id = self._account_hint(session, row.id)
                account = session.get(Account, account_id) if account_id else None
                result.append({
                    "id": row.id, "occurred_at": row.occurred_at,
                    "merchant": row.merchant or "未记录商户", "amount": row.amount,
                    "currency": row.currency, "event_type": row.event_type,
                    "category": self._expense_category(session, row.id),
                    "account_id": account_id,
                    "account": f"{account.platform} · {account.name}" if account else "支付账户待确认",
                    "sources": sorted({item.provider for item in sources}),
                })
            return result

    def propose_reclassification(self, transaction_id, allocations, *, scope="personal",
                                 payer_account_id=None, model_name="DETERMINISTIC_LOCAL",
                                 recorded_at=None):
        """Prepare a proxy/split proposal; no ledger mutation occurs here.

        Allocations must cover the full original amount. ``EXPENSE`` represents
        the user's own consumption and ``RECEIVABLE`` requires a person name.
        """
        if not allocations:
            raise ValueError("拆分明细不能为空")
        knowledge_time = recorded_timestamp(recorded_at)
        with self.db.session() as session:
            tx = session.get(CanonicalTransaction, transaction_id)
            if not tx or tx.scope != scope or tx.event_type not in EXPENSE_EVENTS:
                raise ValueError("只能纠正当前账套中已识别的费用交易")
            effective_time = tx.effective_at or tx.occurred_at
            if not session.scalar(select(JournalEntry.id).where(JournalEntry.transaction_id == tx.id)):
                raise ValueError("交易尚未入账，不能生成账务纠错")
            normalized = []
            total = Decimal(0)
            receivable_total = Decimal(0)
            for item in allocations:
                kind = str(item.get("component_type", "")).upper()
                value = _positive(item.get("amount"))
                if kind not in {"EXPENSE", "RECEIVABLE"}:
                    raise ValueError("拆分类型必须是 EXPENSE 或 RECEIVABLE")
                person = str(item.get("person_name", "")).strip()
                if kind == "RECEIVABLE" and not person:
                    raise ValueError("代付拆分必须指定应收对象")
                normalized.append({"component_type": kind, "amount": str(value),
                                   "person_name": person})
                total += value
                if kind == "RECEIVABLE":
                    receivable_total += value
            if total != tx.amount:
                raise ValueError(f"拆分总额必须等于原交易金额 {tx.amount}")
            if receivable_total <= 0:
                raise ValueError("纠错方案至少需要一笔应收拆分")
            payer_account_id = payer_account_id or self._account_hint(session, tx.id)
            if payer_account_id is not None:
                account = session.get(Account, payer_account_id)
                if not account:
                    raise ValueError("付款账户不存在")
                if account.currency != tx.currency:
                    raise ValueError("付款账户币种与交易不一致")
            payload = {
                "original_transaction_id": tx.id,
                "original_event_type": tx.event_type,
                "original_category": self._expense_category(session, tx.id),
                "payer_account_id": payer_account_id,
                "allocations": normalized,
            }
            impact = {
                "net_worth": "0", "income": "0",
                "consumption": str(-receivable_total),
                "receivables": str(receivable_total),
            }
            proposal_type = "PROXY_PURCHASE" if len(normalized) == 1 else "SPLIT_EXPENSE"
            proposal = CorrectionProposal(
                scope=scope, transaction_id=tx.id, proposal_type=proposal_type,
                payload_json=canonical_json(payload), impact_json=canonical_json(impact),
                evidence_json=canonical_json({"transaction_status": tx.status}),
                model_name=model_name)
            target_guard = self._transaction_target_guard(session, tx.id)
            proposal.evidence_json = self._with_guard(
                {"transaction_status": tx.status}, target_guard)
            session.add(proposal); session.flush()
            self._event(session, proposal.id, "PROPOSAL_READY", "PROPOSAL_CREATED", "AI",
                        {"ledger_changed": False}, effective_at=effective_time,
                        recorded_at=knowledge_time)
            self._event(session, proposal.id, "READY_TO_CONFIRM", "VALIDATION_PASSED",
                        payload={"balanced": True, "total": str(total)},
                        effective_at=effective_time, recorded_at=knowledge_time)
            return self.get(proposal.id, session=session)

    def propose_settlement(self, receivable_id, receiving_account_id, amount, occurred_at, *,
                           scope="personal", model_name="DETERMINISTIC_LOCAL",
                           recorded_at=None):
        value = _positive(amount)
        effective_time = _aware(occurred_at)
        knowledge_time = recorded_timestamp(recorded_at)
        with self.db.session() as session:
            receivable = session.get(Receivable, receivable_id)
            account = session.get(Account, receiving_account_id)
            group = session.get(TransactionGroup, receivable.group_id) if receivable else None
            if not receivable or not group or group.scope != scope:
                raise ValueError("应收款不存在或不属于当前账套")
            settled = session.scalar(select(func.coalesce(func.sum(ReceivableSettlement.amount), 0)).where(
                ReceivableSettlement.receivable_id == receivable.id))
            remaining = receivable.original_amount - Decimal(settled)
            if value > remaining:
                raise ValueError("回款金额超过应收余额")
            if not account or account.currency != receivable.currency:
                raise ValueError("回款账户不存在或币种不一致")
            payload = {"receivable_id": receivable.id, "receiving_account_id": account.id,
                       "amount": str(value), "occurred_at": effective_time,
                       "remaining_before": str(remaining),
                       "remaining_after": str(remaining-value)}
            impact = {"net_worth": "0", "income": "0", "consumption": "0",
                      "cash": str(value), "receivables": str(-value)}
            proposal = CorrectionProposal(scope=scope, transaction_id=None,
                proposal_type="RECEIVABLE_SETTLEMENT", payload_json=canonical_json(payload),
                impact_json=canonical_json(impact),
                evidence_json=self._with_guard({}, self._position_target_guard(
                    session, "RECEIVABLE", receivable.id)), model_name=model_name)
            session.add(proposal); session.flush()
            self._event(session, proposal.id, "READY_TO_CONFIRM", "VALIDATION_PASSED", "AI",
                        {"ledger_changed": False}, effective_at=effective_time,
                        recorded_at=knowledge_time)
            return self.get(proposal.id, session=session)

    def get(self, proposal_id, *, session=None):
        def load(active):
            proposal = active.get(CorrectionProposal, proposal_id)
            if not proposal:
                raise ValueError("纠错方案不存在")
            event = active.scalar(select(CorrectionEvent).where(
                CorrectionEvent.proposal_id == proposal.id).order_by(
                CorrectionEvent.id.desc()).limit(1))
            public_evidence = json.loads(proposal.evidence_json)
            # Target-state guards are durable domain controls, not public
            # evidence payload.  Keep them in the row for confirmation while
            # preventing the internal structure from leaking through API
            # response models.
            public_evidence.pop("_target_guard", None)
            return {"id": proposal.id, "scope": proposal.scope,
                    "transaction_id": proposal.transaction_id,
                    "proposal_type": proposal.proposal_type,
                    "payload": json.loads(proposal.payload_json),
                    "impact": json.loads(proposal.impact_json),
                    "evidence": public_evidence,
                    "model": proposal.model_name,
                    "state": event.state if event else "IDLE"}
        if session is not None:
            return load(session)
        with self.db.session() as active:
            return load(active)

    @staticmethod
    def _person(session, scope, name):
        row = session.scalar(select(Person).where(
            Person.scope == scope, Person.display_name == name, Person.active.is_(True)))
        if row:
            return row
        code = "CORR-" + hashlib.sha256((scope + "\0" + name).encode()).hexdigest()[:16]
        row = Person(scope=scope, code=code, display_name=name, kind="OTHER")
        session.add(row); session.flush()
        return row

    @staticmethod
    def _applied_lineage(session, transaction_id):
        proposals = session.scalars(select(CorrectionProposal).where(
            CorrectionProposal.transaction_id == transaction_id).order_by(
            CorrectionProposal.id)).all()
        lineage = []
        for proposal in proposals:
            event = session.scalar(select(CorrectionEvent).where(
                CorrectionEvent.proposal_id == proposal.id).order_by(
                CorrectionEvent.id.desc()).limit(1))
            if event is None or event.state != "APPLIED":
                continue
            lineage.append({
                "proposal_id": proposal.id,
                "proposal_type": proposal.proposal_type,
                "event_id": event.id,
                "payload_sha256": hashlib.sha256(
                    proposal.payload_json.encode("utf-8")).hexdigest(),
            })
        return lineage

    @classmethod
    def _transaction_target_guard(cls, session, transaction_id):
        tx = session.get(CanonicalTransaction, transaction_id)
        if tx is None:
            raise ValueError("原交易不存在")
        state = {
            "target_type": "CANONICAL_TRANSACTION",
            "transaction_id": tx.id,
            "scope": tx.scope,
            "identity": tx.identity,
            "event_type": tx.event_type,
            "amount": str(tx.amount),
            "currency": tx.currency,
            "effective_at": tx.effective_at,
            "recorded_at": tx.recorded_at,
            "status": tx.status,
            "applied_lineage": cls._applied_lineage(session, tx.id),
        }
        return cls._guard(state)

    @staticmethod
    def _position_target_guard(session, kind, position_id):
        model = Receivable if kind == "RECEIVABLE" else Payable
        settlement_model = (ReceivableSettlement if kind == "RECEIVABLE"
                            else PayableSettlement)
        fk = (ReceivableSettlement.receivable_id if kind == "RECEIVABLE"
              else settlement_model.payable_id)
        position = session.get(model, position_id)
        if position is None:
            raise ValueError(f"{kind} position not found")
        settlements = session.scalars(select(settlement_model).where(
            fk == position_id).order_by(settlement_model.id)).all()
        relation_field = (FundFlowRelation.receivable_id if kind == "RECEIVABLE"
                          else FundFlowRelation.payable_id)
        relations = session.scalars(select(FundFlowRelation).where(
            relation_field == position_id).order_by(FundFlowRelation.id)).all()
        state = {
            "target_type": kind,
            "position_id": position.id,
            "group_id": position.group_id,
            "original_amount": str(position.original_amount),
            "remaining_amount": str(position.remaining_amount),
            "currency": position.currency,
            "status": position.status,
            "settlements": [{
                "id": row.id, "transaction_id": row.transaction_id,
                "amount": str(row.amount), "effective_at": row.effective_at,
                "recorded_at": row.recorded_at,
            } for row in settlements],
            "relations": [{
                "id": row.id, "transaction_id": row.transaction_id,
                "relation_type": row.relation_type, "amount": str(row.amount),
                "status": row.status,
            } for row in relations],
        }
        return CorrectionService._guard(state)

    @staticmethod
    def _applied_proposal_target_guard(session, proposal_id):
        proposal = session.get(CorrectionProposal, proposal_id)
        if proposal is None:
            raise ValueError("纠错方案不存在")
        events = session.scalars(select(CorrectionEvent).where(
            CorrectionEvent.proposal_id == proposal_id).order_by(CorrectionEvent.id)).all()
        descendants = session.scalars(select(CorrectionProposal).where(
            CorrectionProposal.proposal_type == "REVERSAL",
            CorrectionProposal.payload_json.contains(
                f'"target_proposal_id":{proposal_id}')).order_by(
            CorrectionProposal.id)).all()
        applied_descendants = []
        for child in descendants:
            event = session.scalar(select(CorrectionEvent).where(
                CorrectionEvent.proposal_id == child.id).order_by(
                CorrectionEvent.id.desc()).limit(1))
            if event is not None and event.state == "APPLIED":
                applied_descendants.append({"proposal_id": child.id, "event_id": event.id})
        state = {
            "target_type": "APPLIED_PROPOSAL",
            "proposal_id": proposal.id,
            "transaction_id": proposal.transaction_id,
            "payload_sha256": hashlib.sha256(
                proposal.payload_json.encode("utf-8")).hexdigest(),
            "applied_event_ids": [row.id for row in events if row.state == "APPLIED"],
            "applied_reversal_proposals": applied_descendants,
        }
        return CorrectionService._guard(state)

    @staticmethod
    def _guard(state):
        digest = hashlib.sha256(canonical_json(state).encode("utf-8")).hexdigest()
        return {"version": digest, "state": state}

    @staticmethod
    def _with_guard(evidence, guard):
        value = dict(evidence or {})
        value["_target_guard"] = guard
        return canonical_json(value)

    def _assert_proposal_target(self, session, proposal):
        evidence = json.loads(proposal.evidence_json or "{}")
        expected = evidence.get("_target_guard")
        if not expected or not expected.get("version"):
            raise TargetStateConflict("proposal has no frozen target economic state")
        payload = json.loads(proposal.payload_json or "{}")
        if proposal.proposal_type in {"PROXY_PURCHASE", "SPLIT_EXPENSE"}:
            current = self._transaction_target_guard(session, proposal.transaction_id)
        elif proposal.proposal_type == "RECEIVABLE_SETTLEMENT":
            current = self._position_target_guard(
                session, "RECEIVABLE", int(payload["receivable_id"]))
        elif proposal.proposal_type == "POSITION_REVERSAL":
            current = self._position_target_guard(
                session, str(payload["position_type"]).upper(), int(payload["position_id"]))
        elif proposal.proposal_type == "REVERSAL":
            current = self._applied_proposal_target_guard(
                session, int(payload["target_proposal_id"]))
        else:
            raise TargetStateConflict("proposal type has no target economic state guard")
        if current["version"] != expected["version"]:
            raise TargetStateConflict(
                "correction target changed after proposal creation",
                expected=expected["version"], current=current["version"])

    def confirm(self, proposal_id, *, confirmed=False, actor="USER", feedback_mode="ONE_TIME",
                recorded_at=None, reason="USER_CONFIRMED", confirmation_evidence=None):
        if not confirmed:
            raise ValueError("用户二次确认后才能执行纠错")
        if feedback_mode not in {"ONE_TIME", "REMIND_SIMILAR", "RULE_CANDIDATE"}:
            raise ValueError("无效的学习反馈模式")
        knowledge_time = recorded_timestamp(recorded_at)
        with self.db.atomic():
            proposal = self.get(proposal_id)
            confirmation = dict(confirmation_evidence or {})
            if proposal["state"] != "READY_TO_CONFIRM":
                raise ValueError("纠错方案当前不可确认")
            with self.db.session() as session:
                proposal_row = session.get(CorrectionProposal, proposal_id)
                self._assert_proposal_target(session, proposal_row)
            if proposal["proposal_type"] == "RECEIVABLE_SETTLEMENT":
                effective_time = proposal["payload"]["occurred_at"]
            else:
                with self.db.session() as session:
                    original = session.get(CanonicalTransaction, proposal["transaction_id"])
                    if original is None:
                        raise ValueError("原交易不存在")
                    effective_time = original.effective_at or original.occurred_at
            with self.db.session() as session:
                self._event(session, proposal_id, "APPLYING", "USER_CONFIRMED", actor,
                            {"reason": reason, "confirmation_evidence": confirmation},
                            effective_at=effective_time, recorded_at=knowledge_time)
            if proposal["proposal_type"] == "RECEIVABLE_SETTLEMENT":
                from src.services.fund_flow import UnifiedLedger
                data = proposal["payload"]
                tx_id = UnifiedLedger(self.db).settle_receivable(
                    proposal["scope"], data["occurred_at"], data["receivable_id"],
                    data["receiving_account_id"], data["amount"], memo="用户确认的对话式回款",
                    recorded_at=knowledge_time)
                applied = [tx_id]
            else:
                applied = [self._apply_reclassification(proposal, recorded_at=knowledge_time)]
            with self.db.session() as session:
                self._event(session, proposal_id, "APPLIED", "CORRECTION_APPLIED", actor,
                            {"transaction_ids": applied, "reason": reason,
                             "confirmation_evidence": confirmation,
                             "effective_at": _aware(effective_time),
                             "recorded_at": knowledge_time},
                            effective_at=effective_time, recorded_at=knowledge_time)
                memory_status = "REVIEW_REQUIRED" if feedback_mode == "RULE_CANDIDATE" else feedback_mode
                rule = ({"action": "PROXY_PURCHASE_CANDIDATE", "auto_apply": False,
                         "requires_review": True, "source_proposal_id": proposal_id}
                        if feedback_mode == "RULE_CANDIDATE" else {})
                session.add(CorrectionMemory(scope=proposal["scope"], proposal_id=proposal_id,
                    mode=feedback_mode, status=memory_status, rule_json=canonical_json(rule)))
                session.add(AuditLog(action="CORRECTION_APPLIED", payload=canonical_json({
                    "proposal_id": proposal_id, "actor": actor,
                    "applied_transaction_ids": applied, "feedback_mode": feedback_mode,
                    "effective_at": _aware(effective_time), "recorded_at": knowledge_time,
                    "reason": reason, "confirmation_evidence": confirmation})))
            return self.get(proposal_id)

    def save_draft(self, proposal_id, actor="USER", *, recorded_at=None):
        if self.state(proposal_id) not in {"PROPOSAL_READY", "READY_TO_CONFIRM", "USER_EDITING"}:
            raise ValueError("当前方案不能保存为草稿")
        knowledge_time = recorded_timestamp(recorded_at)
        with self.db.session() as session:
            self._event(session, proposal_id, "DRAFT", "SAVED_AS_DRAFT", actor,
                        recorded_at=knowledge_time)
        return self.get(proposal_id)

    def _apply_reclassification(self, proposal, *, recorded_at=None):
        data = proposal["payload"]
        allocations = data["allocations"]
        receivable_rows = [row for row in allocations if row["component_type"] == "RECEIVABLE"]
        amount = sum((Decimal(row["amount"]) for row in receivable_rows), Decimal(0))
        original = proposal["transaction_id"]
        with self.db.session() as session:
            tx = session.get(CanonicalTransaction, original)
            group = TransactionGroup(scope=proposal["scope"],
                group_key=f"correction:{proposal['id']}", event_type="CORRECTION_RECLASSIFICATION",
                original_amount=tx.amount, currency=tx.currency,
                payer_account_id=data.get("payer_account_id"), status="OPEN",
                description=f"纠正原交易 #{original}")
            session.add(group); session.flush()
            created = []
            for row in receivable_rows:
                person = self._person(session, proposal["scope"], row["person_name"])
                receivable = Receivable(group_id=group.id, person_id=person.id,
                    original_amount=Decimal(row["amount"]), remaining_amount=Decimal(row["amount"]),
                    currency=tx.currency, status="OPEN", description="对话式纠错产生的应收")
                session.add(receivable); session.flush()
                created.append((row, person.id, receivable.id))
            currency = tx.currency
            original_occurred_at = tx.occurred_at
        evidence = self.ledger.ingest(proposal["scope"], "CORRECTION_SERVICE",
            f"proposal-{proposal['id']}", {"event_type": "CORRECTION_RECLASSIFICATION",
            "amount": str(amount), "currency": currency,
            "occurred_at": original_occurred_at,
            "merchant": f"纠正原交易 #{original}"}, f"correction:{proposal['id']}",
            recorded_at=recorded_at)
        correction_tx = evidence["transaction_id"]
        lines = [(f"ASSET:receivable:{rid}", Decimal(row["amount"]), Decimal(0))
                 for row, _, rid in created]
        lines.append((f"EXPENSE:{data['original_category']}", Decimal(0), amount))
        self.ledger.post_lines(correction_tx, lines, confirmed=True, recorded_at=recorded_at)
        with self.db.session() as session:
            group = session.scalar(select(TransactionGroup).where(
                TransactionGroup.group_key == f"correction:{proposal['id']}"))
            for row, person_id, receivable_id in created:
                session.add(TransactionSplit(transaction_id=correction_tx, group_id=group.id,
                    component_type="RECEIVABLE", amount=Decimal(row["amount"]), currency=currency,
                    person_id=person_id, receivable_id=receivable_id,
                    category=data["original_category"]))
                session.add(FundFlowRelation(transaction_id=correction_tx, group_id=group.id,
                    relation_type="CORRECTION_RECLASSIFICATION",
                    from_account_id=data.get("payer_account_id"), person_id=person_id,
                    receivable_id=receivable_id, amount=Decimal(row["amount"]), currency=currency,
                    confidence=Decimal(1), status="VERIFIED",
                    metadata_json=canonical_json({"original_transaction_id": original})))
        return correction_tx

    def propose_reversal(self, applied_proposal_id, *, actor="USER",
                         reason="USER_REQUESTED_REVERSAL", recorded_at=None):
        knowledge_time = recorded_timestamp(recorded_at)
        applied = self.get(applied_proposal_id)
        if applied["state"] != "APPLIED" or applied["proposal_type"] not in {
                "PROXY_PURCHASE", "SPLIT_EXPENSE"}:
            raise ValueError("只有已执行的代付/拆分纠错可以撤销")
        event = next(item for item in reversed(self.timeline(applied_proposal_id))
                     if item["state"] == "APPLIED")
        correction_tx = event["payload"]["transaction_ids"][0]
        with self.db.session() as session:
            if session.scalar(select(CorrectionProposal.id).where(
                    CorrectionProposal.proposal_type == "REVERSAL",
                    CorrectionProposal.payload_json.contains(f'"target_proposal_id":{applied_proposal_id}'))):
                raise ValueError("该纠错已经创建撤销方案")
            splits = session.scalars(select(TransactionSplit).where(
                TransactionSplit.transaction_id == correction_tx,
                TransactionSplit.component_type == "RECEIVABLE")).all()
            amount = sum((row.amount for row in splits), Decimal(0))
            source = session.get(CanonicalTransaction, correction_tx)
            effective_time = source.effective_at or source.occurred_at
            target_guard = self._applied_proposal_target_guard(session, applied_proposal_id)
            proposal = CorrectionProposal(scope=applied["scope"], transaction_id=correction_tx,
                proposal_type="REVERSAL", payload_json=canonical_json({
                    "target_proposal_id": applied_proposal_id,
                    "correction_transaction_id": correction_tx,
                    "effective_at": effective_time, "reason": reason}),
                impact_json=canonical_json({"net_worth": "0", "income": "0",
                    "consumption": str(amount), "receivables": str(-amount)}),
                evidence_json=self._with_guard({}, target_guard), model_name="USER_REQUEST")
            session.add(proposal); session.flush()
            self._event(session, proposal.id, "READY_TO_CONFIRM", "REVERSAL_PROPOSED", actor,
                        {"ledger_changed": False, "reason": reason,
                         "effective_at": effective_time}, effective_at=effective_time,
                        recorded_at=knowledge_time)
            return self.get(proposal.id, session=session)

    def propose_position_reversal(self, position_type, position_id, *,
                                  actor, reason, recorded_at=None):
        """Propose an explicit receivable/payable position reversal.

        This is distinct from cash settlement.  Existing settlement history is
        consulted first and any partially or fully settled position fails
        closed for manual review.
        """
        kind = str(position_type).upper()
        if kind not in {"RECEIVABLE", "PAYABLE"}:
            raise ValueError("position_type must be RECEIVABLE or PAYABLE")
        actor = str(actor or "").strip()
        reason = str(reason or "").strip()
        if not actor or not reason:
            raise ValueError("actor and reason are required")
        knowledge_time = recorded_timestamp(recorded_at)
        model = Receivable if kind == "RECEIVABLE" else Payable
        relation_field = (FundFlowRelation.receivable_id if kind == "RECEIVABLE"
                          else FundFlowRelation.payable_id)
        with self.db.session() as session:
            position = session.get(model, position_id)
            if position is None:
                raise ValueError(f"{kind} position not found")
            relation = session.scalar(select(FundFlowRelation).where(
                relation_field == position_id,
                FundFlowRelation.relation_type != f"{kind}_REVERSAL").order_by(
                FundFlowRelation.id).limit(1))
            if relation is None:
                raise ValueError("position creation provenance is incomplete")
            source = session.get(CanonicalTransaction, relation.transaction_id)
            if source is None:
                raise ValueError("position source transaction not found")
            decision = full_reversal_decision(session, kind, position_id)
            effective_time = source.effective_at or source.occurred_at
            category = self._expense_category(session, source.id)
            proposal = CorrectionProposal(
                scope=source.scope, transaction_id=source.id,
                proposal_type="POSITION_REVERSAL",
                payload_json=canonical_json({
                    "position_type": kind, "position_id": position_id,
                    "source_transaction_id": source.id,
                    "effective_at": effective_time, "category": category,
                    "currency": position.currency, "amount": str(position.original_amount),
                    "reason": reason,
                }),
                impact_json=canonical_json({
                    "net_worth": "0", "income": "0",
                    "receivables" if kind == "RECEIVABLE" else "payables":
                        str(-position.original_amount),
                }),
                evidence_json=canonical_json({
                    "creation_relation_id": relation.id,
                    "_target_guard": self._position_target_guard(
                        session, kind, position_id),
                    "reconciliation": {key: (str(value) if isinstance(value, Decimal) else value)
                                       for key, value in decision.items()},
                }),
                model_name="S04_RC10_POSITION_REVERSAL",
            )
            session.add(proposal)
            session.flush()
            state = ("READY_TO_CONFIRM" if decision["decision"] == "ALLOW"
                     else "REVIEW_REQUIRED")
            audit_decision = {
                key: (str(value) if isinstance(value, Decimal) else value)
                for key, value in decision.items()
            }
            self._event(session, proposal.id, state, "POSITION_REVERSAL_PROPOSED",
                        actor, {"ledger_changed": False, "reason": reason,
                                "position_type": kind, "position_id": position_id,
                                "decision": audit_decision},
                        effective_at=effective_time, recorded_at=knowledge_time)
            return self.get(proposal.id, session=session)

    def confirm_position_reversal(self, proposal_id, *, confirmed=False, actor,
                                  recorded_at, confirmation_evidence):
        if not confirmed:
            raise ValueError("position reversal requires explicit confirmation")
        actor = str(actor or "").strip()
        confirmation = dict(confirmation_evidence or {})
        if not actor or not confirmation:
            raise ValueError("actor and confirmation evidence are required")
        knowledge_time = recorded_timestamp(recorded_at)
        with self.db.atomic():
            proposal = self.get(proposal_id)
            with self.db.session() as session:
                proposal_row = session.get(CorrectionProposal, proposal_id)
                self._assert_proposal_target(session, proposal_row)
            if proposal["proposal_type"] != "POSITION_REVERSAL":
                raise ValueError("proposal is not a position reversal")
            if proposal["state"] == "REVIEW_REQUIRED":
                return proposal
            if proposal["state"] != "READY_TO_CONFIRM":
                raise ValueError("position reversal proposal is not confirmable")
            data = proposal["payload"]
            kind = data["position_type"]
            position_id = data["position_id"]
            model = Receivable if kind == "RECEIVABLE" else Payable
            with self.db.session() as session:
                position = session.get(model, position_id)
                if position is None:
                    raise ValueError(f"{kind} position not found")
                decision = full_reversal_decision(session, kind, position_id)
                if decision["decision"] != "ALLOW":
                    audit_decision = {
                        key: (str(value) if isinstance(value, Decimal) else value)
                        for key, value in decision.items()
                    }
                    self._event(session, proposal_id, "REVIEW_REQUIRED",
                                "POSITION_REVERSAL_REJECTED", actor, {
                                    "ledger_changed": False,
                                    "position_type": kind, "position_id": position_id,
                                    "reason": data["reason"], "decision": audit_decision,
                                    "confirmation_evidence": confirmation,
                                }, effective_at=data["effective_at"],
                                recorded_at=knowledge_time)
                    session.add(AuditLog(action="POSITION_REVERSAL_REJECTED",
                        payload=canonical_json({
                            "proposal_id": proposal_id, "actor": actor,
                            "recorded_at": knowledge_time, "decision": audit_decision,
                        })))
                    return self.get(proposal_id)
                if position.status == "CANCELLED":
                    raise ValueError("position is already reversed")
                amount = position.original_amount
                currency = position.currency
            evidence = self.ledger.ingest(
                proposal["scope"], "CORRECTION_SERVICE",
                f"position-reversal-{proposal_id}", {
                    "event_type": "CORRECTION_REVERSAL", "amount": str(amount),
                    "currency": currency, "occurred_at": data["effective_at"],
                    "merchant": f"Reverse {kind} #{position_id}",
                }, f"position-reversal:{proposal_id}", recorded_at=knowledge_time)
            reversal_tx = evidence["transaction_id"]
            if kind == "RECEIVABLE":
                lines = [
                    (f"EXPENSE:{data['category']}", amount, Decimal(0)),
                    (f"ASSET:receivable:{position_id}", Decimal(0), amount),
                ]
            else:
                lines = [
                    (f"LIABILITY:payable:{position_id}", amount, Decimal(0)),
                    (f"EXPENSE:{data['category']}", Decimal(0), amount),
                ]
            self.ledger.post_lines(reversal_tx, lines, confirmed=True,
                                   recorded_at=knowledge_time)
            with self.db.session() as session:
                position = session.get(model, position_id)
                position.remaining_amount = Decimal(0)
                position.status = "CANCELLED"
                session.add(FundFlowRelation(
                    transaction_id=reversal_tx, group_id=position.group_id,
                    relation_type=f"{kind}_REVERSAL",
                    receivable_id=position_id if kind == "RECEIVABLE" else None,
                    payable_id=position_id if kind == "PAYABLE" else None,
                    person_id=position.person_id, amount=amount, currency=currency,
                    confidence=Decimal(1), status="VERIFIED",
                    metadata_json=canonical_json({
                        "proposal_id": proposal_id,
                        "source_transaction_id": data["source_transaction_id"],
                        "reason": data["reason"],
                    })))
                self._event(session, proposal_id, "APPLIED", "POSITION_REVERSAL",
                            actor, {
                                "transaction_ids": [reversal_tx],
                                "position_type": kind, "position_id": position_id,
                                "effective_at": data["effective_at"],
                                "recorded_at": knowledge_time,
                                "reason": data["reason"],
                                "confirmation_evidence": confirmation,
                            }, effective_at=data["effective_at"],
                            recorded_at=knowledge_time)
                session.add(AuditLog(action="POSITION_REVERSAL", payload=canonical_json({
                    "proposal_id": proposal_id, "reversal_transaction_id": reversal_tx,
                    "position_type": kind, "position_id": position_id,
                    "effective_at": data["effective_at"],
                    "recorded_at": knowledge_time, "actor": actor,
                    "reason": data["reason"],
                    "confirmation_evidence": confirmation,
                })))
            return self.get(proposal_id)

    def confirm_reversal(self, proposal_id, *, confirmed=False, actor="USER",
                         recorded_at=None, confirmation_evidence=None):
        if not confirmed:
            raise ValueError("撤销历史纠错需要二次确认")
        knowledge_time = recorded_timestamp(recorded_at)
        with self.db.atomic():
            proposal = self.get(proposal_id)
            confirmation = dict(confirmation_evidence or {})
            if proposal["proposal_type"] == "REVERSAL" and proposal["state"] == "REVIEW_REQUIRED":
                # A rejected automatic full reversal is a stable, idempotent
                # decision. A new manual workflow must be proposed explicitly.
                return proposal
            if proposal["proposal_type"] != "REVERSAL" or proposal["state"] != "READY_TO_CONFIRM":
                raise ValueError("撤销方案当前不可执行")
            with self.db.session() as session:
                proposal_row = session.get(CorrectionProposal, proposal_id)
                self._assert_proposal_target(session, proposal_row)
            correction_tx = proposal["payload"]["correction_transaction_id"]
            with self.db.session() as session:
                source = session.get(CanonicalTransaction, correction_tx)
                splits = session.scalars(select(TransactionSplit).where(
                    TransactionSplit.transaction_id == correction_tx,
                    TransactionSplit.component_type == "RECEIVABLE")).all()
                amount = sum((row.amount for row in splits), Decimal(0))
                category = splits[0].category if splits else "消费"
                group = session.get(TransactionGroup, splits[0].group_id) if splits else None
                if not splits or not group or group.payer_account_id is None:
                    raise ValueError("撤销所需的付款账户或应收证据不完整")
                account_id = group.payer_account_id
                currency = source.currency
                effective_time = source.effective_at or source.occurred_at
                reason = proposal["payload"].get("reason", "USER_REQUESTED_REVERSAL")
                decisions = [full_reversal_decision(
                    session, "RECEIVABLE", row.receivable_id) for row in splits]
                blocked = [row for row in decisions if row["decision"] == "REVIEW_REQUIRED"]
                if blocked:
                    audit_positions = [{key: (str(value) if isinstance(value, Decimal) else value)
                                        for key, value in row.items()} for row in blocked]
                    reason_code = ("RECONCILIATION_CONTRADICTION" if any(
                        row["decision_reason"] == "RECONCILIATION_CONTRADICTION"
                        for row in blocked) else
                        "SETTLED_POSITION_REQUIRES_MANUAL_REVERSAL")
                    payload = {
                        "ledger_changed": False,
                        "settlement_appended": False,
                        "original_transaction_id": correction_tx,
                        "effective_at": effective_time,
                        "recorded_at": knowledge_time,
                        "actor": actor,
                        "reason": reason,
                        "reason_code": reason_code,
                        "confirmation_evidence": confirmation,
                        "position_reconciliations": audit_positions,
                    }
                    self._event(
                        session, proposal_id, "REVIEW_REQUIRED",
                        "CORRECTION_REVERSAL_REJECTED", actor, payload,
                        effective_at=effective_time, recorded_at=knowledge_time)
                    session.add(AuditLog(
                        action="CORRECTION_REVERSAL_REJECTED",
                        payload=canonical_json({
                            "proposal_id": proposal_id,
                            "target_proposal_id": proposal["payload"]["target_proposal_id"],
                            **payload,
                        })))
                    return self.get(proposal_id)
            evidence = self.ledger.ingest(proposal["scope"], "CORRECTION_SERVICE",
                f"reversal-{proposal_id}", {"event_type": "CORRECTION_REVERSAL",
                "amount": str(amount), "currency": currency,
                "occurred_at": effective_time,
                "merchant": f"撤销纠错 #{proposal['payload']['target_proposal_id']}"},
                f"correction-reversal:{proposal_id}", recorded_at=knowledge_time)
            reversal_tx = evidence["transaction_id"]
            lines = [(f"EXPENSE:{category}", amount, Decimal(0))]
            lines.extend((f"ASSET:receivable:{row.receivable_id}", Decimal(0), row.amount)
                         for row in splits)
            self.ledger.post_lines(reversal_tx, lines, confirmed=True,
                                   recorded_at=knowledge_time)
            with self.db.session() as session:
                for row in splits:
                    session.add(ReceivableSettlement(receivable_id=row.receivable_id,
                        transaction_id=reversal_tx, account_id=account_id,
                        amount=row.amount, occurred_at=effective_time,
                        effective_at=effective_time, recorded_at=knowledge_time,
                        temporal_quality="EXPLICIT_BITEMPORAL"))
                    receivable = session.get(Receivable, row.receivable_id)
                    receivable.remaining_amount = Decimal(0)
                    receivable.status = "CANCELLED"
                self._event(session, proposal_id, "APPLIED", "CORRECTION_REVERSAL", actor,
                            {"transaction_ids": [reversal_tx],
                             "original_transaction_id": correction_tx,
                             "reversal_transaction_id": reversal_tx,
                             "effective_at": effective_time,
                             "recorded_at": knowledge_time, "reason": reason,
                             "confirmation_evidence": confirmation},
                            effective_at=effective_time, recorded_at=knowledge_time)
                session.add(AuditLog(action="CORRECTION_REVERSAL", payload=canonical_json({
                    "proposal_id": proposal_id, "target_proposal_id":
                    proposal["payload"]["target_proposal_id"],
                    "original_transaction_id": correction_tx,
                    "reversal_transaction_id": reversal_tx,
                    "effective_at": effective_time, "recorded_at": knowledge_time,
                    "actor": actor, "reason": reason,
                    "confirmation_evidence": confirmation})))
            return self.get(proposal_id)
