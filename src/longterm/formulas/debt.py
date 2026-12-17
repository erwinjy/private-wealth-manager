"""Debt cost comparison; not equivalent to an uncertain investment return."""
from . import nonnegative


def paydown_equivalent(effective_apr, deductible_fraction=0, marginal_tax_rate=0):
    """Simple after-tax APR proxy; excludes prepayment penalties and cash reserve needs."""
    apr=nonnegative(effective_apr); fraction=nonnegative(deductible_fraction); tax=nonnegative(marginal_tax_rate)
    if fraction>1 or tax>1:
        raise ValueError('Tax fractions must be in [0,1]')
    return apr*(1-fraction*tax)
