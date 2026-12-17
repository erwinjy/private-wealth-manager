"""Deterministic exposure checks with UNKNOWN instead of invented look-through data."""
from decimal import Decimal as D
from .policy_engine import evaluate
from .formulas import nonnegative
from .formulas.risk import portfolio_risk,recovery

VERSION='risk-1'


def look_through(fund_weights,holdings):
    """Aggregate shared underlyings only with complete verified fund composition."""
    from .formulas.risk import weights
    weights(fund_weights.values());result={}
    for fund,weight in fund_weights.items():
        if fund not in holdings:return {'status':'UNKNOWN','missing':[fund]}
        weights(holdings[fund].values())
        for security,share in holdings[fund].items():
            result[security]=result.get(security,D(0))+nonnegative(weight)*nonnegative(share)
    return dict(status='CALCULATED',exposures={k:str(v) for k,v in result.items()})


def assess(ips,facts):
    from .strategic_context import prepare
    facts=prepare(ips,facts)
    policy=evaluate(ips,facts);alerts=[]
    for violation in policy['violations']:
        level='L3_IMPORTANT' if violation=='LIQUIDITY_SHORTFALL' else 'L2_ATTENTION'
        if violation in {'DATA_INCOMPLETE','IPS_UNCONFIRMED'}:level='L3_IMPORTANT'
        alerts.append(dict(level=level,rule=violation))
    loss=facts.get('drawdown')
    recovery_needed=str(recovery(loss)) if loss is not None and D(str(loss))<1 else None
    return dict(version=VERSION,alerts=alerts or [dict(level='L0_NORMAL',rule='WITHIN_KNOWN_LIMITS')],
        recovery_required=recovery_needed,policy=policy,strategic_report=facts.get('strategic_report'),
        unknown_dimensions=[key for key in ('sector','region','currency','manager','settlement','lockups','behavior') if key not in facts])
