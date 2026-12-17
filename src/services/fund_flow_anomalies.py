"""Action Center findings for unexplained or inconsistent fund movements."""
from decimal import Decimal

from sqlalchemy import select

from src.models.entities import (
    CanonicalTransaction, FundFlowRelation, JournalEntry, JournalLine,
    Payable, PayableSettlement, Receivable, ReceivableSettlement, TransactionGroup,
)


class FundFlowAnomalyDetector:
    def __init__(self, db):
        self.db = db

    def scan(self, scope):
        findings = []
        with self.db.session() as s:
            posted = s.scalars(select(JournalEntry).join(CanonicalTransaction).where(
                CanonicalTransaction.scope == scope)).all()
            for entry in posted:
                lines = s.scalars(select(JournalLine).where(JournalLine.entry_id == entry.id)).all()
                debit = sum((row.debit for row in lines), Decimal(0)); credit = sum((row.credit for row in lines), Decimal(0))
                if debit != credit:
                    findings.append({"code": "UNBALANCED_JOURNAL", "severity": "P0", "entry_id": entry.id})
            relation_ids = {r.transaction_id for r in s.scalars(select(FundFlowRelation).join(
                CanonicalTransaction, CanonicalTransaction.id == FundFlowRelation.transaction_id).where(
                    CanonicalTransaction.scope == scope))}
            for tx in s.scalars(select(CanonicalTransaction).where(
                CanonicalTransaction.scope == scope, CanonicalTransaction.status == "VERIFIED")):
                if tx.id not in relation_ids:
                    findings.append({"code": "UNEXPLAINED_VERIFIED_TRANSACTION", "severity": "P1", "transaction_id": tx.id})
            for row in s.scalars(select(Receivable).join(TransactionGroup).where(TransactionGroup.scope == scope)):
                settled = sum((item.amount for item in s.scalars(select(ReceivableSettlement).where(
                    ReceivableSettlement.receivable_id == row.id))), Decimal(0))
                if settled > row.original_amount or row.remaining_amount < 0:
                    findings.append({"code": "RECEIVABLE_OVER_SETTLED", "severity": "P1", "receivable_id": row.id})
            for row in s.scalars(select(Payable).join(TransactionGroup).where(TransactionGroup.scope == scope)):
                settled = sum((item.amount for item in s.scalars(select(PayableSettlement).where(
                    PayableSettlement.payable_id == row.id))), Decimal(0))
                if settled > row.original_amount or row.remaining_amount < 0:
                    findings.append({"code": "PAYABLE_OVER_SETTLED", "severity": "P1", "payable_id": row.id})
        return findings
