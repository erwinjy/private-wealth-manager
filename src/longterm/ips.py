"""User-confirmed IPS, no implicit personal allocation or risk defaults."""
from dataclasses import dataclass
from decimal import Decimal
from .formulas import number, nonnegative, positive
from .formulas.risk import weights


@dataclass(frozen=True)
class IPS:
    version: str
    confirmed: bool
    horizon_years: Decimal
    primary_goal: str
    max_acceptable_drawdown: Decimal
    emergency_fund_months_min: Decimal
    target_allocation: dict
    rebalance_absolute_band: Decimal
    single_theme_max: Decimal
    all_theme_max: Decimal
    single_security_max: Decimal
    new_money_first: bool
    review_frequency: str
    decision_cooling_hours: Decimal

    @classmethod
    def from_dict(cls,values):
        required=set(cls.__dataclass_fields__)
        if set(values)!=required:raise ValueError('IPS requires all personal fields; no defaults applied')
        fields=dict(values)
        for key in ('confirmed','new_money_first'):
            if type(fields[key]) is not bool:raise ValueError('Boolean IPS field required')
        for key in ('horizon_years','emergency_fund_months_min','decision_cooling_hours'):
            fields[key]=positive(fields[key]) if key=='horizon_years' else nonnegative(fields[key])
        for key in ('max_acceptable_drawdown','rebalance_absolute_band','single_theme_max','all_theme_max','single_security_max'):
            fields[key]=nonnegative(fields[key])
            if fields[key]>1:raise ValueError('IPS rate must be a fraction in [0,1]')
        if fields['single_theme_max']>fields['all_theme_max']:raise ValueError('Theme limits inconsistent')
        if not fields['version'] or not fields['primary_goal']:raise ValueError('Version and goal required')
        if fields['review_frequency'] not in {'MONTHLY','QUARTERLY','ANNUALLY'}:raise ValueError('Unsupported review frequency')
        fields['target_allocation']={str(k):number(v) for k,v in fields['target_allocation'].items()}
        weights(fields['target_allocation'].values())
        return cls(**fields)
