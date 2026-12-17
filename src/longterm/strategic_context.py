"""Shared deterministic context for risk, proposals and UI; never persists facts."""
from decimal import Decimal as D
from .strategic_bucket_resolver import aggregate
from .strategy_blueprint import TOP_LEVEL_LABELS, validate_blueprint, leaf_targets


def prepare(ips, facts):
    result=dict(facts)
    if set(ips.target_allocation)!=set(TOP_LEVEL_LABELS):return result
    result['strategic_ready']=False
    try:
        bp=validate_blueprint(facts['strategy_blueprint'])
        if bp['top_level']!=ips.target_allocation:return result
        report=aggregate(facts['strategic_holdings'],facts['as_of'])
        result.update(strategic_report=report,allocation=report['allocation'],values=report['values'],
                      leaf_values=report['leaf_values'],leaf_targets=leaf_targets(bp))
        result['leaf_drift']={k:report['leaf_allocation'][k]-v for k,v in leaf_targets(bp).items()}
        for key in ('single_theme_weight','all_theme_weight'):
            result[key]=max(D(str(facts.get(key,0))),report[key])
        result['strategic_ready']=(report['coverage']==1 and not report['missing_values']
            and facts.get('liabilities_complete') is True and facts.get('cashflow_complete') is True)
    except (KeyError,ValueError,TypeError,ArithmeticError):pass
    return result
