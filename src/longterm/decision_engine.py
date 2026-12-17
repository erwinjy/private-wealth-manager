"""Fail-closed proposal engine. LLM suggestions do not override accounting or IPS."""
from datetime import timedelta
from decimal import Decimal as D
from .policy_engine import evaluate, VERSION as POLICY_VERSION
from .formulas.allocation import allocate_new_money
from ..providers.contracts import utc
from ..providers.secrets import public_context

VERSION='decision-1'
ACTIONS={'HOLD','WAIT','REBALANCE_WITH_NEW_MONEY','REBALANCE','REDUCE_RISK','INCREASE_LIQUIDITY',
         'DEBT_PAYDOWN_REVIEW','GOAL_FUNDING_ADJUSTMENT','RESEARCH_REQUIRED','REVIEW_REQUIRED'}


def decide(ips, facts, market_facts, as_of, research=(), cases=()):
    """Produces evidence-bound proposal. No orders, postings or user confirmations."""
    from .strategic_context import prepare
    facts=public_context(prepare(ips,facts)); cutoff=utc(as_of)
    market=[dict(symbol=q.symbol,price=str(q.price),source=q.source,status=q.status_at(cutoff),
                 observed_at=q.observed_at,published_at=q.published_at,retrieved_at=q.retrieved_at) for q in market_facts]
    action='REVIEW_REQUIRED'; reason='DATA_QUALITY'; plan={}; policy=dict(ips_checks=[],violations=['DATA_INCOMPLETE'],allowed_actions=['REVIEW_REQUIRED'])
    # Inputs require documented complete coverage, including initial balances and evidence dates.
    ready=facts.get('status')=='VERIFIED' and facts.get('coverage_complete') is True
    ready=ready and facts.get('as_of')==as_of and ips.confirmed
    ready=ready and bool(market) and all(m['status'] in {'OFFICIAL','VERIFIED','REALTIME'} for m in market)
    ready=ready and facts.get('strategic_ready') is not False
    if ready:
        try:policy=evaluate(ips,facts)
        except (ValueError,TypeError,KeyError):ready=False
    if ready and 'DATA_INCOMPLETE' not in policy['violations']:
        violations=policy['violations']
        if 'LIQUIDITY_SHORTFALL' in violations:
            action='INCREASE_LIQUIDITY'; reason='EMERGENCY_RESERVE'
        elif facts.get('high_cost_debt') is True:
            action='DEBT_PAYDOWN_REVIEW'; reason='HIGH_COST_DEBT'
        elif any(v not in {'ALLOCATION_DRIFT'} for v in violations):
            action='REVIEW_REQUIRED'; reason='HARD_IPS_LIMIT'
        elif 'ALLOCATION_DRIFT' in violations:
            if facts.get('new_money') is not None and D(facts['new_money'])>0 and ips.new_money_first:
                try:
                    candidate=allocate_new_money(facts.get('leaf_values',facts['values']),facts.get('leaf_targets',ips.target_allocation),facts['new_money'])
                    # Without costs/reserve after contribution, output WAIT instead of trade amounts.
                    if facts.get('costs_known') is True and facts.get('reserve_after_plan_confirmed') is True:
                        action='REBALANCE_WITH_NEW_MONEY'; reason='UNDERWEIGHT_GAPS'; plan=public_context(candidate)
                    else:action='WAIT'; reason='COST_OR_RESERVE_UNKNOWN'
                except (ValueError,KeyError,TypeError):action='REVIEW_REQUIRED'; reason='PLAN_INPUT_INVALID'
            else:action='WAIT'; reason='NEW_MONEY_OR_PLAN_REQUIRED'
        else:action='HOLD'; reason='INSIDE_POLICY_BANDS'
    # Case/news evidence must have been known by decision time. No fabricated case support.
    available=[r for r in research if r.get('verified') is True and 'available_at' in r and utc(r['available_at'])<=cutoff]
    support=[c for c in cases if c.get('verified') is True and 'available_at' in c and utc(c['available_at'])<=cutoff and D(str(c.get('applicability_score',0)))>=60]
    if action not in {'HOLD','WAIT','REVIEW_REQUIRED'} and (not available or not support):
        action='REVIEW_REQUIRED'; reason='RESEARCH_OR_CASE_EVIDENCE_MISSING'; plan={}
    policy['allowed_actions']=[action]
    return public_context(dict(action=action,status='PROPOSAL',confidence='0.75' if ready else '0',
        confidence_basis='Rule coverage indicator, not a forecast probability',facts=facts,market_basis=market,
        trigger_rule=reason,calculations=plan,**policy,historical_case_support=support,
        formula_support=['allocation.drift','goals.liquidity_months'],counterarguments=[
            '交易成本、税费及流动性约束可能改变方案优劣；缺少证据时等待复核。'],
        risks=['未来收益未知；行情和账户数据可能过期。'],implementation=plan,
        costs_and_constraints={'known':facts.get('costs_known',False)},what_if_no_action={'type':'HOLD','forecast':'UNKNOWN'},
        review_at=(cutoff+timedelta(days=30)).isoformat(),data_quality={'sufficient':ready},sources=available,
        versions={'decision':VERSION,'policy':POLICY_VERSION,'ips':ips.version,'prompt':'proposal-1','model':'DETERMINISTIC'}))
