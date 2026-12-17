"""Versioned deterministic formulas; rates are fractions, not percentages."""
from decimal import Decimal

VERSION = 'formulas-1'


def number(value):
    if isinstance(value, (float, bool)):
        raise ValueError('Use Decimal, integer or decimal string')
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError('Finite decimal required')
    return result


def nonnegative(value):
    value = number(value)
    if value < 0:
        raise ValueError('Nonnegative value required')
    return value


def positive(value):
    value = number(value)
    if value <= 0:
        raise ValueError('Positive value required')
    return value
