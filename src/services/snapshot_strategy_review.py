"""Desktop review entry: use actual snapshot evidence and fail closed on missing facts."""
from datetime import datetime,timezone
from src.longterm.ips import IPS
from src.longterm.versions import RevisionStore
from src.longterm.decision_engine import decide
from src.longterm.risk_engine import assess
from src.services.ledger import current_holdings,latest_snapshot
from src.services.strategic_evidence import StrategicEvidenceStore
from src.services.valuation_v1 import MarketEvidenceStore
from src.models.entities import Instrument
from src.reviews.decision_log import DecisionLog


def review_snapshot(db,account_id,day):
    store=RevisionStore(db);active=store.active('IPS')
    if not active:return dict(action='REVIEW_REQUIRED',reason='IPS_UNCONFIRMED',implementation={})
    ips=IPS.from_dict(active['payload']);pair=store.active_policy()
    # This read-only desktop snapshot has no certified whole-household cashflow or
    # liability completeness. Those facts are not fabricated from an account total.
    as_of=datetime.now(timezone.utc).isoformat()
    evidence=StrategicEvidenceStore(db);market_store=MarketEvidenceStore(db)
    rows=[];market=[]
    with db.session() as s:
        holdings,complete=current_holdings(s,account_id,day)
        for iid,(holding,observed) in holdings.items():
            instrument=s.get(Instrument,iid);symbol=instrument.code or str(iid)
            rows.append(dict(symbol=symbol,name=instrument.name,value=holding.market_value if observed==day else None,
                             metadata=evidence.at(symbol,as_of)))
            quotes=market_store.at(symbol,as_of)
            if quotes:market.append(quotes[0])
        snapshot=latest_snapshot(s,account_id,day)
        rows.append(dict(symbol='ACCOUNT_CASH',value=snapshot.cash if snapshot and snapshot.captured_at==day else None))
    facts=dict(as_of=as_of,status='UNKNOWN',coverage_complete=complete,strategic_holdings=rows,
        strategy_blueprint=pair['strategy']['payload'] if pair else {},cashflow_complete=False,
        liabilities_complete=False,allocation={},liquid_assets=None,monthly_essential_spend=None,
        single_security_weight=None,single_theme_weight=None,all_theme_weight=None,drawdown=None)
    proposal=decide(ips,facts,market,as_of)
    risk=assess(ips,facts)
    decision_id=DecisionLog(db).freeze(as_of,proposal,dict(account_id=account_id,snapshot_day=day,
        ips_revision_id=active['id'],risk=risk))
    return dict(action=proposal['action'],decision_id=decision_id,proposal=proposal,risk=risk)
