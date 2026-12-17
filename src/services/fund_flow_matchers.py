"""Deterministic relationship matching; no LLM or silent amount-only merges."""
from decimal import Decimal


def _decimal(value):
    return Decimal(str(value))


class InternalTransferMatcher:
    """Score an outgoing/incoming pair using the specification's evidence weights."""

    def score(self, outgoing, incoming, *, same_owner=False, description_match=False,
              counterparty_match=False, receivable_outstanding=False):
        # A known receivable has semantic priority over a coincident own-account transfer.
        if receivable_outstanding:
            return {"kind": "RECEIVABLE_SETTLEMENT", "match_score": Decimal("1"),
                    "status": "REVIEW_REQUIRED", "reason": "存在待结清应收，优先按应收回款解释"}
        score = Decimal(0)
        if _decimal(outgoing.get("amount")) == _decimal(incoming.get("amount")): score += Decimal(".40")
        if outgoing.get("currency") == incoming.get("currency"): score += Decimal(".05")
        if outgoing.get("occurred_at") and incoming.get("occurred_at"): score += Decimal(".20")
        if same_owner: score += Decimal(".20")
        if description_match: score += Decimal(".10")
        if counterparty_match: score += Decimal(".05")
        if score >= Decimal(".95"):
            status = "AUTO_MATCHED"
        elif score >= Decimal(".70"):
            status = "REVIEW_REQUIRED"
        else:
            status = "INDEPENDENT"
        return {"kind": "INTERNAL_TRANSFER", "match_score": min(score, Decimal(1)), "status": status}


class ReceivableMatcher:
    """Rank a payment against open receivables without changing the ledger."""

    def score(self, payment, receivable, *, person_match=False, memo_match=False,
              original_description_match=False, history_match=False):
        amount = _decimal(payment.get("amount")); remaining = _decimal(receivable.get("remaining_amount"))
        score = Decimal(0)
        if amount <= remaining: score += Decimal(".35")
        if amount == remaining: score += Decimal(".15")
        if payment.get("currency") == receivable.get("currency"): score += Decimal(".10")
        if person_match: score += Decimal(".20")
        if memo_match: score += Decimal(".10")
        if original_description_match: score += Decimal(".05")
        if history_match: score += Decimal(".05")
        status = "AUTO_MATCHED" if score >= Decimal(".95") else "REVIEW_REQUIRED" if score >= Decimal(".70") else "INDEPENDENT"
        return {"match_score": min(score, Decimal(1)), "status": status,
                "receivable_id": receivable.get("id")}
