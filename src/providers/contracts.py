from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from typing import Protocol


def utc(value):
    value = datetime.fromisoformat(value) if isinstance(value,str) else value
    if value.tzinfo is None:
        raise ValueError('Timezone required')
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class MarketFact:
    symbol: str
    price: Decimal
    currency: str
    source: str
    observed_at: str
    published_at: str
    retrieved_at: str
    verification_status: str
    kind: str = 'EOD'

    def __post_init__(self):
        if not isinstance(self.price,Decimal) or not self.price.is_finite() or self.price<=0:
            raise ValueError('Positive Decimal price required')
        if self.verification_status not in {'OFFICIAL','VERIFIED','ESTIMATED','UNKNOWN','MOCK'}:
            raise ValueError('Invalid verification status')
        if self.kind not in {'EOD','NAV','TICK'}:
            raise ValueError('Invalid quote kind')
        if not self.symbol or not self.source or not self.currency:
            raise ValueError('Market provenance required')
        if utc(self.observed_at)>utc(self.published_at) or utc(self.published_at)>utc(self.retrieved_at):
            raise ValueError('Inconsistent market timestamps')

    def status_at(self, as_of, max_age=timedelta(days=3), live_age=timedelta(minutes=1)):
        cutoff=utc(as_of)
        # Conservative contemporaneous knowledge: later downloads cannot appear in old snapshots.
        if max(utc(self.published_at),utc(self.retrieved_at))>cutoff:
            return 'UNKNOWN'
        if self.verification_status=='MOCK':return 'MOCK'
        if cutoff-utc(self.observed_at)>max_age:return 'STALE'
        if self.kind=='TICK' and self.verification_status in {'VERIFIED','OFFICIAL'} and cutoff-utc(self.observed_at)<=live_age:
            return 'REALTIME'
        return self.verification_status

    @property
    def observation_time(self):
        return self.observed_at

    @property
    def available_at(self):
        return self.published_at

    @property
    def as_of(self):
        return self.observed_at

    @property
    def quality(self):
        return self.verification_status


@dataclass(frozen=True)
class ProviderResult:
    status: str
    facts: tuple = ()
    reason: str = ''


class MarketDataProvider(Protocol):
    def fetch(self, symbol: str, day: str) -> ProviderResult: ...


class FundNAVProvider(MarketDataProvider, Protocol):
    pass


class NewsProvider(Protocol):
    def search(self, query: str, as_of: str) -> ProviderResult: ...


class EmailProvider(Protocol):
    def collect(self, cursor: str | None) -> ProviderResult: ...


class LLMProvider(Protocol):
    def propose(self, evidence: dict) -> ProviderResult: ...


class DisconnectedProvider:
    """Same explicit result across all unavailable external service types."""
    def fetch(self,*args):return ProviderResult('DISCONNECTED',reason='Provider not configured')
    search=fetch
    collect=fetch
    propose=fetch


class MockMarketProvider:
    def __init__(self,facts):
        if any(f.verification_status!='MOCK' for f in facts):
            raise ValueError('Mock fixtures must be tagged MOCK')
        self.facts=tuple(facts)

    def fetch(self,symbol,day):
        return ProviderResult('MOCK',tuple(f for f in self.facts if f.symbol==symbol and f.observed_at[:10]==day))
