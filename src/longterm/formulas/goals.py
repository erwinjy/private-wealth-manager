"""Goal math with explicit end-of-period contributions."""
from . import number, nonnegative, positive


def target_contribution(goal, initial, rate, periods):
    """End-of-period saving required; already funded goals return zero."""
    goal=nonnegative(goal); initial=nonnegative(initial); r=number(rate); n=positive(periods)
    growth=positive(1+r)**n
    return max((goal-initial)/n if r==0 else (goal-initial*growth)*r/(growth-1),0)


def liquidity_months(liquid_assets, essential_monthly_spend):
    """Verified spend must be positive; missing/zero spending is not infinite safety."""
    return nonnegative(liquid_assets)/positive(essential_monthly_spend)
