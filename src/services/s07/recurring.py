"""Deterministic recurring-pattern analysis. No database writes."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import statistics

from src.services.transaction_pipeline import merchant_key
from .contracts import RecurringCandidate, RecurringStatus, decimal_money


@dataclass(frozen=True)
class RecurringEvent:
    transaction_id: int
    merchant: str
    currency: str
    amount: Decimal
    effective_at: str
    recorded_at: str | None = None
    direction: str = "OUTFLOW"


class RecurringEngine:
    def __init__(self, *, amount_tolerance_ratio=Decimal("0.08")):
        self.amount_tolerance_ratio = decimal_money(amount_tolerance_ratio)
        if self.amount_tolerance_ratio < 0 or self.amount_tolerance_ratio > Decimal("1"):
            raise ValueError("amount tolerance must be between 0 and 1")

    @staticmethod
    def _aware(value: str) -> datetime:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None or dt.utcoffset() is None:
            raise ValueError("recurring timestamps must be timezone-aware")
        return dt.astimezone(timezone.utc)

    @staticmethod
    def _cadence(days: float) -> tuple[str, int] | None:
        if 5 <= days <= 9:
            return ("WEEKLY", 7)
        if 12 <= days <= 17:
            return ("BIWEEKLY", 14)
        if 25 <= days <= 35:
            return ("MONTHLY", 30)
        if 80 <= days <= 100:
            return ("QUARTERLY", 91)
        if 330 <= days <= 400:
            return ("ANNUAL", 365)
        return None

    def detect(self, events: list[RecurringEvent], *, as_of: str,
               knowledge_as_of: str | None = None) -> list[RecurringCandidate]:
        cutoff = self._aware(as_of)
        knowledge_cutoff = self._aware(knowledge_as_of) if knowledge_as_of is not None else None
        groups = defaultdict(list)
        for event in events:
            when = self._aware(event.effective_at)
            if knowledge_cutoff is not None:
                if event.recorded_at is None:
                    continue
                if self._aware(event.recorded_at) > knowledge_cutoff:
                    continue
            amount = decimal_money(event.amount)
            if amount < 0:
                raise ValueError("recurring event amount must be non-negative")
            if when > cutoff:
                continue
            groups[(merchant_key(event.merchant), event.currency, event.direction)].append(
                (event, when, amount)
            )
        result: list[RecurringCandidate] = []
        for (merchant, currency, direction), rows in groups.items():
            if len(rows) < 3:
                continue
            rows.sort(key=lambda row: row[1])
            intervals = [
                (rows[i][1] - rows[i - 1][1]).total_seconds() / 86400
                for i in range(1, len(rows))
            ]
            cadence = self._cadence(statistics.median(intervals))
            if cadence is None:
                continue
            cadence_name, cadence_days = cadence
            amounts = [r[2] for r in rows]
            typical = sum(amounts, Decimal("0")) / Decimal(len(amounts))
            allowed = max(typical * self.amount_tolerance_ratio, Decimal("0.01"))
            if any(abs(a - typical) > allowed for a in amounts):
                continue
            last = rows[-1][1]
            expected = last + timedelta(days=cadence_days)
            window = max(2, round(cadence_days * 0.12))
            spread = max(amounts) - min(amounts)
            amount_stability = Decimal("1") - min(
                Decimal("1"), spread / max(typical, Decimal("0.01"))
            )
            cadence_stability = Decimal("1")
            if len(intervals) > 1:
                dev = Decimal(str(statistics.pstdev(intervals)))
                cadence_stability = Decimal("1") - min(
                    Decimal("1"), dev / Decimal(str(max(cadence_days, 1)))
                )
            confidence = (
                Decimal("0.45") * amount_stability
                + Decimal("0.45") * cadence_stability
                + Decimal("0.10") * min(Decimal("1"), Decimal(len(rows)) / Decimal("6"))
            ).quantize(Decimal("0.0001"))
            pattern_key = hashlib.sha256(
                f"{merchant}\0{currency}\0{direction}\0{cadence_name}".encode()
            ).hexdigest()
            result.append(RecurringCandidate(
                pattern_key=pattern_key,
                merchant_key=merchant,
                direction=direction,
                currency=currency,
                cadence=cadence_name,
                typical_amount=typical,
                amount_tolerance=allowed,
                first_seen_at=rows[0][1].isoformat(),
                last_seen_at=last.isoformat(),
                next_expected_start=(expected - timedelta(days=window)).isoformat(),
                next_expected_end=(expected + timedelta(days=window)).isoformat(),
                occurrence_count=len(rows),
                confidence=confidence,
                status=RecurringStatus.CANDIDATE,
                evidence_transaction_ids=tuple(r[0].transaction_id for r in rows),
                computed_as_of=cutoff.isoformat(),
            ))
        return sorted(result, key=lambda item: (item.merchant_key, item.currency, item.cadence))
