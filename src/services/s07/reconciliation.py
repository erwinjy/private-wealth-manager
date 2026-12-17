"""Deterministic source-vs-canonical reconciliation. No balancing writes."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from .contracts import ReconciliationCode, ReconciliationItem, decimal_money


@dataclass(frozen=True)
class SourceRecord:
    source_id: str
    identity: str
    amount: Decimal
    currency: str
    effective_at: str
    source_identity: str | None = None
    payload_hash: str | None = None


@dataclass(frozen=True)
class CanonicalRecord:
    canonical_id: int
    identity: str
    amount: Decimal
    currency: str
    effective_at: str


class ReconciliationEngine:
    def __init__(self, *, date_tolerance_days: int = 0):
        if date_tolerance_days < 0:
            raise ValueError("date tolerance must be non-negative")
        self.date_tolerance_days = date_tolerance_days

    @staticmethod
    def _aware(value: str) -> datetime:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None or dt.utcoffset() is None:
            raise ValueError("reconciliation timestamps must be timezone-aware")
        return dt.astimezone(timezone.utc)

    def reconcile(self, sources: list[SourceRecord],
                  canonicals: list[CanonicalRecord]) -> list[ReconciliationItem]:
        source_groups = defaultdict(list)
        canonical_groups = defaultdict(list)
        for row in sources:
            decimal_money(row.amount)
            self._aware(row.effective_at)
            source_groups[row.identity].append(row)
        for row in canonicals:
            decimal_money(row.amount)
            self._aware(row.effective_at)
            canonical_groups[row.identity].append(row)
        result: list[ReconciliationItem] = []
        for identity in sorted(set(source_groups) | set(canonical_groups)):
            srows = source_groups.get(identity, [])
            crows = canonical_groups.get(identity, [])
            if not srows:
                result.append(self._item(ReconciliationCode.MISSING_IN_SOURCE, identity,
                                         srows, crows,
                                         "canonical event has no matching source evidence"))
                continue
            if not crows:
                result.append(self._item(ReconciliationCode.MISSING_IN_LEDGER, identity,
                                         srows, crows,
                                         "source evidence has no canonical/ledger-side event"))
                continue
            if len(crows) != 1:
                result.append(self._item(ReconciliationCode.UNRESOLVED, identity,
                                         srows, crows,
                                         "multiple canonical rows share one economic identity"))
                continue
            # Legacy callers that cannot supply provider/message identity keep the
            # conservative RC18 behavior: multiple opaque rows are duplicates.
            if len(srows) > 1 and all(row.source_identity is None for row in srows):
                result.append(self._item(
                    ReconciliationCode.DUPLICATE_SOURCE, identity, srows, crows,
                    "multiple opaque source records reuse the same economic identity",
                ))
                continue
            source_keys = [
                row.source_identity or f"id:{row.source_id}"
                for row in srows
            ]
            if len(source_keys) != len(set(source_keys)):
                result.append(self._item(
                    ReconciliationCode.DUPLICATE_SOURCE, identity, srows, crows,
                    "the same source identity appears more than once",
                ))
                continue

            canonical = crows[0]
            if any(source.currency != canonical.currency for source in srows):
                result.append(self._item(ReconciliationCode.UNRESOLVED, identity,
                                         srows, crows,
                                         "one or more source currencies differ from canonical"))
                continue
            if any(decimal_money(source.amount) != decimal_money(canonical.amount)
                   for source in srows):
                result.append(self._item(ReconciliationCode.AMOUNT_MISMATCH, identity,
                                         srows, crows,
                                         "one or more source amounts differ from canonical"))
                continue
            if any(
                abs((self._aware(source.effective_at) -
                     self._aware(canonical.effective_at)).total_seconds()) / 86400
                > self.date_tolerance_days
                for source in srows
            ):
                result.append(self._item(ReconciliationCode.DATE_MISMATCH, identity,
                                         srows, crows,
                                         "one or more source effective dates differ from canonical"))
                continue
            result.append(self._item(
                ReconciliationCode.MATCHED, identity, srows, crows,
                "all independent source evidence corroborates the canonical event",
            ))
        return result

    @staticmethod
    def _item(code, identity, srows, crows, explanation):
        source = srows[0] if srows else None
        canonical = crows[0] if crows else None
        return ReconciliationItem(
            code=code,
            identity=identity,
            source_ids=tuple(r.source_id for r in srows),
            canonical_ids=tuple(r.canonical_id for r in crows),
            source_amount=decimal_money(source.amount) if source else None,
            canonical_amount=decimal_money(canonical.amount) if canonical else None,
            currency=(source.currency if source else canonical.currency if canonical else None),
            source_effective_at=source.effective_at if source else None,
            canonical_effective_at=canonical.effective_at if canonical else None,
            explanation=explanation,
        )
