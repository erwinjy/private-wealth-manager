"""External facts are evidence, never ledger or canonical transaction facts.

The default gateway is disconnected.  A deterministic fixture provider is
available for contract tests and offline development; no live provider is
advertised or contacted by this module.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Protocol


FAMILIES = frozenset({
    "market.cn", "market.fx", "market.gold", "market.fund_nav",
    "market.global_index", "market.fixed_income", "market.fund_holdings",
    "market.corporate_actions", "research.web",
})
MAX_PAGE_SIZE = 200
MAX_SCAN_PER_PAGE = 1000


def _instant(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    return parsed.astimezone(timezone.utc)


def _micros(value: datetime) -> int:
    delta = value - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return ((delta.days * 86400 + delta.seconds) * 1_000_000 +
            delta.microseconds)


@dataclass(frozen=True)
class ExternalFact:
    family: str
    key: str
    provider_id: str
    source_id: str
    source_reference: str
    observed_at: str
    recorded_at: str
    effective_at: str
    quality: str
    confidence: Decimal
    value: Decimal | None = None
    unit: str | None = None
    content_digest: str | None = None
    fixture: bool = True

    def __post_init__(self) -> None:
        if self.family not in FAMILIES:
            raise ValueError("unsupported external-data family")
        if not all((self.key, self.provider_id, self.source_id, self.source_reference)):
            raise ValueError("external provenance is required")
        observed = _instant(self.observed_at)
        recorded = _instant(self.recorded_at)
        _instant(self.effective_at)
        if recorded < observed:
            raise ValueError("recorded time cannot precede observation")
        if not isinstance(self.confidence, Decimal) or not self.confidence.is_finite() or not 0 <= self.confidence <= 1:
            raise ValueError("finite Decimal confidence in [0,1] required")
        if self.value is not None and (not isinstance(self.value, Decimal) or not self.value.is_finite()):
            raise ValueError("external numeric values require finite Decimal")
        if self.quality not in {"OFFICIAL", "VERIFIED", "ESTIMATED", "PARTIAL", "UNKNOWN"}:
            raise ValueError("invalid external quality")
        if self.content_digest is not None and (len(self.content_digest) != 64 or
                                                any(c not in "0123456789abcdefABCDEF" for c in self.content_digest)):
            raise ValueError("content digest must be SHA256")
        if self.fixture and self.quality in {"OFFICIAL", "VERIFIED"}:
            raise ValueError("fixture evidence cannot claim verified or official quality")
        if not self.fixture:
            raise ValueError("live adapters are not configured in S08")

    @property
    def fact_id(self) -> str:
        from src.api.serialization import canonical_request_hash
        return canonical_request_hash(self)


class ExternalProvider(Protocol):
    mode: str

    def page(self, family: str, key: str, economic_cutoff: datetime,
             knowledge_cutoff: datetime | None, limit: int,
             cursor: int) -> tuple[tuple[ExternalFact, ...], int | None, int]: ...


class FixtureProvider:
    """Indexed deterministic adapter; each query inspects at most 1,000 rows."""

    mode = "FIXTURE_ONLY"

    def __init__(self, facts: tuple[ExternalFact, ...] | list[ExternalFact]):
        groups: dict[tuple[str, str], list[ExternalFact]] = {}
        for fact in facts:
            if not fact.fixture:
                raise ValueError("fixture provider accepts fixture facts only")
            groups.setdefault((fact.family, fact.key), []).append(fact)
        self._groups = {
            group: tuple(sorted(rows, key=lambda fact: (_instant(fact.effective_at), fact.source_id), reverse=True))
            for group, rows in groups.items()
        }
        self._effective = {
            group: tuple(-_micros(_instant(fact.effective_at)) for fact in rows)
            for group, rows in self._groups.items()
        }

    def page(self, family: str, key: str, economic_cutoff: datetime,
             knowledge_cutoff: datetime | None, limit: int,
             cursor: int) -> tuple[tuple[ExternalFact, ...], int | None, int]:
        group = (family, key)
        rows = self._groups.get(group, ())
        if not rows:
            return (), None, 0
        # The index is descending by effective time, represented by ascending
        # negative epoch seconds; no future economic fact can enter the page.
        start = bisect_left(self._effective[group], -_micros(economic_cutoff))
        position = start + cursor
        found: list[ExternalFact] = []
        scanned = 0
        while position < len(rows) and scanned < MAX_SCAN_PER_PAGE and len(found) < limit:
            fact = rows[position]
            if knowledge_cutoff is None or _instant(fact.recorded_at) <= knowledge_cutoff:
                found.append(fact)
            scanned += 1
            position += 1
        next_cursor = position - start if position < len(rows) else None
        return tuple(found), next_cursor, scanned


class ExternalDataGateway:
    def __init__(self, provider: ExternalProvider | None = None,
                 *, max_age: timedelta = timedelta(days=3)):
        self.provider = provider
        if max_age <= timedelta(0):
            raise ValueError("positive freshness window required")
        self.max_age = max_age

    def capabilities(self) -> list[dict[str, str | bool]]:
        mode = self.provider.mode if self.provider is not None else "DISCONNECTED"
        return [{"family": family, "status": mode, "live": False,
                 "accounting_authority": False} for family in sorted(FAMILIES)]

    def query(self, *, family: str, key: str, economic_as_of: str,
              knowledge_as_of: str | None = None, limit: int = 100,
              cursor: int = 0) -> dict:
        if family not in FAMILIES:
            raise ValueError("unsupported external-data family")
        if not key.strip() or len(key) > 256:
            raise ValueError("nonblank key of at most 256 characters required")
        if not 1 <= limit <= MAX_PAGE_SIZE or cursor < 0:
            raise ValueError("invalid bounded page request")
        economic = _instant(economic_as_of)
        knowledge = _instant(knowledge_as_of) if knowledge_as_of is not None else None
        if self.provider is None:
            return {"family": family, "key": key, "status": "DISCONNECTED",
                    "items": [], "limit": limit, "cursor": cursor,
                    "next_cursor": None, "scanned": 0,
                    "economic_as_of": economic_as_of, "knowledge_as_of": knowledge_as_of,
                    "accounting_authority": False}
        facts, next_cursor, scanned = self.provider.page(
            family, key, economic, knowledge, limit, cursor)
        items = []
        for fact in facts:
            observed = _instant(fact.observed_at)
            # A late observation may restate an earlier effective date, but
            # must never masquerade as contemporaneously current evidence.
            freshness = ("LATE_OBSERVATION" if observed > economic else
                         "STALE" if economic - observed > self.max_age else "CURRENT")
            items.append({"fact_id": fact.fact_id, "family": fact.family,
                          "key": fact.key, "provider_id": fact.provider_id,
                          "source_id": fact.source_id,
                          "source_reference": fact.source_reference,
                          "observed_at": fact.observed_at,
                          "recorded_at": fact.recorded_at,
                          "effective_at": fact.effective_at,
                          "quality": fact.quality, "confidence": fact.confidence,
                          "value": fact.value, "unit": fact.unit,
                          "content_digest": fact.content_digest,
                          "fixture": fact.fixture,
                          "freshness": freshness})
        return {"family": family, "key": key,
                "status": "PARTIAL" if next_cursor is not None and scanned >= MAX_SCAN_PER_PAGE else "FIXTURE_ONLY",
                "items": items, "limit": limit, "cursor": cursor,
                "next_cursor": next_cursor, "scanned": scanned,
                "economic_as_of": economic_as_of, "knowledge_as_of": knowledge_as_of,
                "accounting_authority": False}
