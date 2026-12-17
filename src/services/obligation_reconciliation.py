"""Decimal-exact receivable/payable conservation checks.

Settlement rows are confirmed append-only facts.  The current position, its
settlement history, and the posted Ledger must agree; a contradiction is
reported explicitly and is never clamped into an apparently valid zero.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal

from sqlalchemy import select

from src.models.entities import (
    CanonicalTransaction, FundFlowRelation, JournalEntry, JournalLine, Payable, PayableSettlement,
    Receivable, ReceivableSettlement,
)


ZERO = Decimal(0)
POSITION_TYPES = {"RECEIVABLE", "PAYABLE"}
HISTORICAL_RECONSTRUCTION = "HISTORICAL_RECONSTRUCTION"
CURRENT_STATE_VALIDATION = "CURRENT_STATE_VALIDATION"
RECONCILIATION_MODES = {HISTORICAL_RECONSTRUCTION, CURRENT_STATE_VALIDATION}


@dataclass(frozen=True)
class ObligationReconciliation:
    position_type: str
    position_id: int
    original_amount: Decimal
    confirmed_settlement_total: Decimal
    confirmed_reversal_total: Decimal
    remaining_amount: Decimal
    stored_remaining_amount: Decimal
    ledger_balance: Decimal
    reconciliation_mode: str
    stored_state_validated: bool
    status: str
    reason_code: str | None

    @property
    def is_reconciled(self):
        return self.status != "RECONCILIATION_CONTRADICTION"

    def as_dict(self):
        return asdict(self)


def inspect_obligation(session, position_type, position_id, *,
                       mode, economic_cutoff=None, knowledge_cutoff=None):
    """Reconcile one position using an explicit current or historical mode.

    Historical reconstruction derives the position exclusively from facts that
    satisfy the supplied economic and knowledge cutoffs. Current-state
    validation additionally compares that derived result with the stored
    subledger row. A cutoff value never changes the mode implicitly.
    """
    kind = str(position_type).upper()
    if kind not in POSITION_TYPES:
        raise ValueError("position_type must be RECEIVABLE or PAYABLE")
    if mode not in RECONCILIATION_MODES:
        raise ValueError(
            "mode must be HISTORICAL_RECONSTRUCTION or CURRENT_STATE_VALIDATION")
    if kind == "RECEIVABLE":
        model, settlement_model = Receivable, ReceivableSettlement
        fk = ReceivableSettlement.receivable_id
        account_code = f"ASSET:receivable:{position_id}"
        ledger_sign = Decimal(1)
    else:
        model, settlement_model = Payable, PayableSettlement
        fk = PayableSettlement.payable_id
        account_code = f"LIABILITY:payable:{position_id}"
        ledger_sign = Decimal(-1)

    position = session.get(model, position_id)
    if position is None:
        raise ValueError(f"{kind} position not found")

    settlement_query = select(settlement_model).where(fk == position_id)
    if economic_cutoff is not None:
        settlement_query = settlement_query.where(
            settlement_model.effective_at <= economic_cutoff)
    if knowledge_cutoff is not None:
        settlement_query = settlement_query.where(
            settlement_model.recorded_at <= knowledge_cutoff)
    settlement_rows = session.scalars(
        settlement_query.order_by(settlement_model.id)).all()
    settlement_total = sum((row.amount for row in settlement_rows), ZERO)
    relation_field = (FundFlowRelation.receivable_id if kind == "RECEIVABLE"
                      else FundFlowRelation.payable_id)
    reversal_query = select(FundFlowRelation, CanonicalTransaction).join(
        CanonicalTransaction,
        CanonicalTransaction.id == FundFlowRelation.transaction_id).where(
        relation_field == position_id,
        FundFlowRelation.relation_type == f"{kind}_REVERSAL")
    if economic_cutoff is not None:
        reversal_query = reversal_query.where(
            CanonicalTransaction.effective_at <= economic_cutoff)
    if knowledge_cutoff is not None:
        reversal_query = reversal_query.where(
            CanonicalTransaction.recorded_at <= knowledge_cutoff)
    reversal_rows = session.execute(reversal_query.order_by(FundFlowRelation.id)).all()
    reversal_total = sum((relation.amount for relation, _ in reversal_rows), ZERO)
    remaining = position.original_amount - settlement_total - reversal_total

    ledger_query = select(JournalLine, JournalEntry).join(
        JournalEntry, JournalEntry.id == JournalLine.entry_id).where(
        JournalLine.account_code == account_code)
    if economic_cutoff is not None:
        ledger_query = ledger_query.where(JournalEntry.effective_at <= economic_cutoff)
    if knowledge_cutoff is not None:
        ledger_query = ledger_query.where(JournalEntry.posted_at <= knowledge_cutoff)
    ledger_rows = session.execute(ledger_query.order_by(JournalLine.id)).all()
    raw_ledger = sum((line.debit - line.credit for line, _ in ledger_rows), ZERO)
    ledger_balance = raw_ledger * ledger_sign

    reason = None
    if settlement_total < ZERO:
        reason = "NEGATIVE_SETTLEMENT_TOTAL"
    elif settlement_total > position.original_amount:
        reason = "SETTLEMENT_TOTAL_EXCEEDS_POSITION"
    elif reversal_total < ZERO:
        reason = "NEGATIVE_REVERSAL_TOTAL"
    elif settlement_total + reversal_total > position.original_amount:
        reason = "SETTLEMENT_AND_REVERSAL_EXCEED_POSITION"
    elif mode == CURRENT_STATE_VALIDATION and position.remaining_amount != remaining:
        reason = "SUBLEDGER_HISTORY_MISMATCH"
    elif ledger_balance != remaining:
        reason = "LEDGER_SUBLEDGER_MISMATCH"

    if reason is not None:
        status = "RECONCILIATION_CONTRADICTION"
    elif remaining == ZERO:
        status = "SETTLED"
    elif settlement_total == ZERO:
        status = "OPEN"
    else:
        status = "PARTIALLY_SETTLED"
    return ObligationReconciliation(
        position_type=kind,
        position_id=position.id,
        original_amount=position.original_amount,
        confirmed_settlement_total=settlement_total,
        confirmed_reversal_total=reversal_total,
        remaining_amount=remaining,
        stored_remaining_amount=position.remaining_amount,
        ledger_balance=ledger_balance,
        reconciliation_mode=mode,
        stored_state_validated=mode == CURRENT_STATE_VALIDATION,
        status=status,
        reason_code=reason,
    )


def full_reversal_decision(session, position_type, position_id):
    """Return the fail-closed decision for an automatic full reversal."""
    state = inspect_obligation(
        session, position_type, position_id, mode=CURRENT_STATE_VALIDATION)
    if not state.is_reconciled:
        reason = "RECONCILIATION_CONTRADICTION"
    elif state.confirmed_reversal_total > ZERO:
        reason = f"ALREADY_REVERSED_{state.position_type}"
    elif state.confirmed_settlement_total == ZERO:
        reason = None
    elif state.confirmed_settlement_total == state.original_amount:
        reason = f"FULLY_SETTLED_{state.position_type}_REVERSAL"
    else:
        reason = f"PARTIALLY_SETTLED_{state.position_type}_REVERSAL"
    result = state.as_dict()
    result.update({
        "decision": "ALLOW" if reason is None else "REVIEW_REQUIRED",
        "decision_reason": reason,
    })
    return result
