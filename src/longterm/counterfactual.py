"""Three shadow portfolios evaluated sequentially using contemporaneous quotes."""
from decimal import Decimal as D
from src.providers.contracts import utc
from .formulas import nonnegative,positive
from .formulas.risk import weights,drawdowns
from .formulas.returns import twr


def compare(initial_values,targets,observations,band,*,fee_rate='0',actual_weights=None):
    """End-of-period deposits, exact fractional holdings, no tax/lockup assumption.

    Observations include as_of, available_at, prices, contribution. Incomplete dates,
    unknown quotes or a future available_at reject the backtest, not forward-fill it.
    Caller supplies splits/dividends-adjusted total-return prices, explicitly verified.
    Gross performance is accompanied by actual fee amounts. No forced borrowing.
    """
    if set(initial_values)!=set(targets):raise ValueError('Asset universes differ')
    weights(targets.values());fee=nonnegative(fee_rate);band=nonnegative(band)
    if fee>=1 or band>1:raise ValueError('Invalid fee or drift fraction')
    if len(observations)<2:raise ValueError('At least two observations required')
    names=('ACTUAL','BUY_AND_HOLD','POLICY_REBALANCED');portfolios={};last=None
    for index,observation in enumerate(observations):
        when=utc(observation['as_of'])
        if utc(observation['available_at'])>when or (last and when<=last):raise ValueError('Future evidence or nonincreasing dates')
        last=when
        if observation.get('price_basis')!='TOTAL_RETURN':raise ValueError('Total-return prices required for shadow comparison')
        prices={k:positive(v) for k,v in observation['prices'].items()}
        if set(prices)!=set(targets):raise ValueError('Missing price')
        contribution=nonnegative(observation.get('contribution','0'))
        if not index:
            if contribution:raise ValueError('Opening contribution must be included in initial values')
            for name in names:
                start=sum(map(nonnegative,initial_values.values()),D(0));positive(start)
                portfolios[name]=dict(units={k:nonnegative(v)/prices[k] for k,v in initial_values.items()},
                    cash=D(0),value=start,returns=[],path=[D(1)],fees=D(0))
            continue
        for name,p in portfolios.items():
            values={k:u*prices[k] for k,u in p['units'].items()};before=sum(values.values(),p['cash'])
            previous=p['value'];p['cash']+=contribution;total=before+contribution
            desired=None
            if name=='POLICY_REBALANCED':
                if any(abs(values[k]/positive(before)-D(str(targets[k])))>band for k in targets) or contribution:
                    desired=targets
            if name=='ACTUAL':desired=(actual_weights or {}).get(observation['as_of'])
            # BUY_AND_HOLD leaves external contributions as cash; frozen initial securities.
            cost=D(0)
            if desired is not None:
                if set(desired)!=set(targets):raise ValueError('Actual target universe mismatch')
                weights(desired.values())
                # Conservative fee budget charged on full notional: both liquidation and purchase.
                cost=total*fee*2
                if cost>=total:raise ValueError('Costs exhaust portfolio')
                investable=total-cost;p['units']={k:investable*D(str(desired[k]))/prices[k] for k in targets};p['cash']=D(0)
            p['fees']+=cost;p['value']=total-cost
            rate=(p['value']-contribution)/positive(previous)-1
            p['returns'].append(rate);p['path'].append(p['path'][-1]*(1+rate))
    return {name:dict(ending_value=p['value'],twr=twr(p['returns']),fees=p['fees'],
        max_drawdown=min(drawdowns(p['path'])),price_basis='TOTAL_RETURN',
        limitations=['fractional holdings','taxes and lockups excluded','conservative full-notional fees']) for name,p in portfolios.items()}
