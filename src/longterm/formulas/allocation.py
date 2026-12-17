"""Allocation math uses only user-supplied targets."""
from decimal import Decimal as D, ROUND_DOWN
from . import nonnegative
from .risk import weights


def drift(current, target):
    """Signed drift; mappings must represent the same asset universe."""
    if set(current)!=set(target):
        raise ValueError('Asset universes differ')
    weights(current.values()); weights(target.values())
    return {k:nonnegative(current[k])-nonnegative(target[k]) for k in current}


def new_money_gaps(current_values, targets, contribution):
    """Underweight gaps after adding the contribution to portfolio total."""
    if set(current_values)!=set(targets):
        raise ValueError('Asset universes differ')
    weights(targets.values())
    total=sum(map(nonnegative,current_values.values()),D(0))+nonnegative(contribution)
    return {k:max(total*nonnegative(targets[k])-nonnegative(v),D(0)) for k,v in current_values.items()}


def allocate_new_money(current_values, targets, contribution, quantum='0.01'):
    """Proportionally fill underweights; round down and return unallocated residue."""
    contribution=nonnegative(contribution); step=nonnegative(quantum)
    if step<=0:
        raise ValueError('Positive currency quantum required')
    gaps=new_money_gaps(current_values,targets,contribution); total=sum(gaps.values(),D(0))
    plan={k:((contribution*v/total/step).to_integral_value(rounding=ROUND_DOWN)*step if total else D(0)) for k,v in gaps.items()}
    return dict(amounts=plan,residual=contribution-sum(plan.values(),D(0)))
