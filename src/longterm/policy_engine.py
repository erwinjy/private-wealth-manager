"""Deterministic hard policy checks for a supplied, fully covered portfolio."""
from decimal import Decimal as D
from .formulas import nonnegative
from .formulas.goals import liquidity_months
from .formulas.allocation import drift

VERSION='policy-1'


def evaluate(ips, facts):
    from .strategic_context import prepare
    facts=prepare(ips,facts)
    checks=[]; violations=[]
    if facts.get('strategic_ready') is False:
        violations=['DATA_INCOMPLETE']
        for key,limit in [('single_theme_weight',ips.single_theme_max),('all_theme_weight',ips.all_theme_max)]:
            if facts.get(key) is not None and nonnegative(facts[key])>limit:violations.append(key.upper())
        return dict(ips_checks=['STRATEGIC_COVERAGE_REQUIRED'],violations=violations,allowed_actions=['REVIEW_REQUIRED'])
    if facts.get('proposed_target_allocation') is not None and facts['proposed_target_allocation']!=ips.target_allocation:
        return dict(ips_checks=['STRATEGY_CHANGE_FORBIDDEN'],violations=['STRATEGY_CHANGE_FORBIDDEN'],allowed_actions=['REVIEW_REQUIRED'])
    if not ips.confirmed:return dict(ips_checks=['IPS_UNCONFIRMED'],violations=['IPS_UNCONFIRMED'],allowed_actions=['REVIEW_REQUIRED'])
    required={'allocation','liquid_assets','monthly_essential_spend','single_security_weight','single_theme_weight','all_theme_weight','drawdown'}
    if not required.issubset(facts) or any(facts[k] is None for k in required):
        return dict(ips_checks=['DATA_INCOMPLETE'],violations=['DATA_INCOMPLETE'],allowed_actions=['REVIEW_REQUIRED'])
    coverage=liquidity_months(facts['liquid_assets'],facts['monthly_essential_spend'])
    checks.append(dict(rule='EMERGENCY_RESERVE',actual=str(coverage),limit=str(ips.emergency_fund_months_min)))
    if coverage<ips.emergency_fund_months_min:violations.append('LIQUIDITY_SHORTFALL')
    for fact,limit in [('single_security_weight',ips.single_security_max),('single_theme_weight',ips.single_theme_max),
                       ('all_theme_weight',ips.all_theme_max),('drawdown',ips.max_acceptable_drawdown)]:
        value=nonnegative(facts[fact])
        if value>1:raise ValueError('Risk fraction exceeds one')
        checks.append(dict(rule=fact,actual=str(value),limit=str(limit)))
        if value>limit:violations.append(fact.upper())
    gaps=drift(facts['allocation'],ips.target_allocation)
    checks.append(dict(rule='ALLOCATION_DRIFT',actual={k:str(v) for k,v in gaps.items()},limit=str(ips.rebalance_absolute_band)))
    if any(abs(v)>=ips.rebalance_absolute_band and v!=0 for v in list(gaps.values())+list(facts.get('leaf_drift',{}).values())):violations.append('ALLOCATION_DRIFT')
    allowed=['HOLD','WAIT'] if not violations else ['REVIEW_REQUIRED']
    return dict(ips_checks=checks,violations=violations,allowed_actions=allowed)


def validate_narrative(candidate, proposal):
    """Untrusted model output may select explanation codes, never actions or prose advice.

    Free text cannot be proved policy compliant by keyword filtering. Render only
    deterministic explanation codes already present in the accepted proposal.
    """
    allowed={proposal.get('trigger_rule')}
    accepted=(isinstance(candidate,dict) and set(candidate)=={'explanation_codes'}
              and isinstance(candidate['explanation_codes'],list)
              and all(isinstance(c,str) and c in allowed for c in candidate['explanation_codes']))
    return dict(accepted=accepted,reason='POLICY_VALIDATED' if accepted else 'UNTRUSTED_ADVICE_BLOCKED',
                explanation_codes=candidate['explanation_codes'] if accepted else [])
