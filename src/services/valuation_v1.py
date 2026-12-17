"""Immutable market evidence and deterministic multi-currency portfolio valuation."""
import hashlib
import json
from decimal import Decimal
from sqlalchemy import select
from src.models.entities import MarketEvidence,PortfolioValuation,AuditLog
from src.providers.contracts import MarketFact,utc
from src.services.general_ledger import canonical_json

VERSION='valuation-1'


def _weaker_status(*values):
    """Compose independent evidence without allowing a strong leg to upgrade a weak one."""
    rank={'UNKNOWN':0,'MOCK':0,'STALE':1,'ESTIMATED':2,'DELAYED':3,
          'OFFICIAL':4,'VERIFIED':4,'REALTIME':4}
    normalized=[str(value or 'UNKNOWN').upper() for value in values]
    return min(normalized,key=lambda value:rank.get(value,0))


class MarketEvidenceStore:
    def __init__(self,db):self.db=db
    def add(self,fact):
        if not isinstance(fact,MarketFact):raise ValueError('MarketFact required')
        body=canonical_json({k:(str(v) if isinstance(v,Decimal) else v) for k,v in fact.__dict__.items()});digest=hashlib.sha256(body.encode()).hexdigest()
        with self.db.session() as s:
            old=s.scalar(select(MarketEvidence).where(MarketEvidence.symbol==fact.symbol,MarketEvidence.source==fact.source,
                MarketEvidence.observed_at==fact.observed_at,MarketEvidence.kind==fact.kind))
            if old:
                # Re-downloading an unchanged close/NAV has a later retrieval
                # timestamp. Preserve the first immutable evidence record; only
                # reject a changed economic fact for the same source/date/kind.
                if (old.price!=fact.price or old.currency!=fact.currency or
                    old.verification_status!=fact.verification_status):
                    raise ValueError('Market evidence conflict')
                return old.id
            row=MarketEvidence(**fact.__dict__,digest=digest);s.add(row);s.flush();s.add(AuditLog(action='MARKET_DATA',payload=canonical_json({'market_evidence_id':row.id,'status':fact.verification_status})));return row.id
    def at(self,symbol,as_of):
        cutoff=utc(as_of);result=[]
        with self.db.session() as s:
            rows=s.scalars(select(MarketEvidence).where(MarketEvidence.symbol==symbol).order_by(MarketEvidence.observed_at.desc())).all()
            for row in rows:
                fact=MarketFact(row.symbol,row.price,row.currency,row.source,row.observed_at,row.published_at,row.retrieved_at,row.verification_status,row.kind)
                if utc(row.observed_at)<=cutoff and utc(row.published_at)<=cutoff and utc(row.retrieved_at)<=cutoff:result.append(fact)
        return result


def value_portfolio(db,scope,as_of,base_currency,positions,market_store):
    """positions: symbol -> {quantity, currency}; cash may use symbol CASH:CCY."""
    components=[];total=Decimal(0);statuses=[]
    for symbol,item in positions.items():
        quantity=Decimal(str(item['quantity']));currency=item['currency']
        if quantity<0:raise ValueError('Long-only position quantity required')
        if symbol.startswith('CASH:'):
            if symbol.split(':',1)[1] != currency:
                raise ValueError('Cash symbol currency conflicts with position currency')
            price=Decimal(1);quote_status='VERIFIED';source='ACCOUNT'
        else:
            facts=market_store.at(symbol,as_of)
            if not facts:components.append({'symbol':symbol,'status':'UNKNOWN'});statuses.append('UNKNOWN');continue
            fact=facts[0]
            if fact.currency != currency:
                raise ValueError('Quote currency conflicts with position currency')
            price=fact.price;quote_status=fact.status_at(as_of);source=fact.source
        fx=Decimal(1);fx_status='VERIFIED'
        if currency!=base_currency:
            facts=market_store.at(f'FX:{currency}/{base_currency}',as_of)
            if not facts:components.append({'symbol':symbol,'status':'UNKNOWN','reason':'FX_MISSING'});statuses.append('UNKNOWN');continue
            fx=facts[0].price;fx_status=facts[0].status_at(as_of)
        status=_weaker_status(quote_status,fx_status)
        statuses.append(status);value=quantity*price*fx;total+=value
        components.append({'symbol':symbol,'quantity':str(quantity),'price':str(price),'fx':str(fx),'value':str(value),'status':status,'source':source})
    allowed={'VERIFIED','OFFICIAL','REALTIME'};status='VERIFIED' if components and all(v in allowed for v in statuses) else 'UNKNOWN'
    if any(v=='STALE' for v in statuses):status='STALE'
    body=canonical_json(components)
    with db.session() as s:
        old=s.scalar(select(PortfolioValuation).where(PortfolioValuation.scope==scope,PortfolioValuation.as_of==utc(as_of).isoformat(),
            PortfolioValuation.currency==base_currency,PortfolioValuation.method_version==VERSION))
        if old:
            if old.components_json!=body:raise ValueError('Valuation already frozen with different inputs')
            return old.id
        row=PortfolioValuation(scope=scope,as_of=utc(as_of).isoformat(),currency=base_currency,total=total if status!='UNKNOWN' else None,
            status=status,components_json=body,method_version=VERSION);s.add(row);s.flush();s.add(AuditLog(action='MARKET_DATA',payload=canonical_json({'valuation_id':row.id,'status':status})));return row.id
