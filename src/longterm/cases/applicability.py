from decimal import Decimal as D
from src.longterm.formulas import nonnegative

WEIGHTS=dict(horizon_match=D('.25'),liquidity_match=D('.20'),access_match=D('.15'),
             tax_cost_match=D('.15'),risk_capacity_match=D('.15'),implementation_simplicity=D('.10'))


def score(components):
    """Explicit 0–100 component scores; absence is not assumed to be a match."""
    if set(components)!=set(WEIGHTS):raise ValueError('All applicability dimensions required')
    normalized={k:nonnegative(v) for k,v in components.items()}
    if any(v>100 for v in normalized.values()):raise ValueError('Scores must be in [0,100]')
    return sum((normalized[k]*w for k,w in WEIGHTS.items()),D(0))
