"""Deterministic returns. No inference of missing cash flows."""
from decimal import Decimal as D
from . import number, nonnegative, positive


def future_value(principal, rate, periods):
    """Period-end compound value; rate and periods must share a frequency."""
    return nonnegative(principal) * positive(1 + number(rate)) ** nonnegative(periods)


def cagr(start, end, years):
    """Endpoint CAGR, not cash-flow-adjusted performance."""
    return (positive(end) / positive(start)) ** (1 / positive(years)) - 1


def real_return(nominal, inflation):
    """Purchasing-power return with inflation greater than -100%."""
    gross = 1 + number(nominal)
    if gross < 0:
        raise ValueError('Return below total loss')
    return gross / positive(1 + number(inflation)) - 1


def net_return(gross, fees=0, taxes=0, trading_cost=0, behavior_drag=0):
    """Approximate additive attribution; all cost components are period return drags."""
    return number(gross) - sum(map(nonnegative, (fees,taxes,trading_cost,behavior_drag)), D(0))


def savings(income, consumption):
    """Refund-adjusted consumption excludes transfers and investment purchases."""
    return number(income) - number(consumption)


def net_worth_growth(saved, investment_pnl, financing_cost, other_revaluation=0):
    """Financing cost must not also be included in consumption/savings."""
    return number(saved)+number(investment_pnl)-nonnegative(financing_cost)+number(other_revaluation)


def twr(period_returns):
    """Chain already flow-adjusted subperiod returns; never fill gaps with zero."""
    values = list(period_returns)
    if not values:
        raise ValueError('Subperiod returns required')
    wealth = D(1)
    for rate in values:
        gross = 1+number(rate)
        if gross < 0:
            raise ValueError('Return below total loss')
        wealth *= gross
    return wealth-1


def active_return(actual_twr, policy_twr):
    """Active return difference, not risk-adjusted alpha."""
    return number(actual_twr)-number(policy_twr)


def decision_value(actual, counterfactual, incremental_costs):
    """All inputs must use the same basis, either amounts or return fractions."""
    return number(actual)-number(counterfactual)-nonnegative(incremental_costs)
