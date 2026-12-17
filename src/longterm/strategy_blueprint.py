"""Editable long-term strategic allocation blueprint.

The recommendation is a starting template only. A user must explicitly confirm it
through the IPS UI before it becomes active policy. Historical IPS revisions are
never overwritten.
"""
from copy import deepcopy
from decimal import Decimal as D

from .formulas import number
from .formulas.risk import weights

VERSION = "strategy-blueprint-2"

TOP_LEVEL_LABELS = {
    "GLOBAL_EQUITY": "股票",
    "CNY_HIGH_QUALITY_BOND": "人民币高质量债券",
    "GOLD": "黄金",
    "CASH_MANAGEMENT": "现金管理",
}

SUB_LEVEL_LABELS = {
    "A_SHARE_BROAD": "A股宽基",
    "HK_CHINA_VALUE": "港股/中国价值",
    "US_BROAD_QDII": "美国宽基 QDII",
    "OTHER_DEVELOPED_QDII": "其他发达市场 QDII",
    "OTHER_EMERGING_QDII": "其他新兴市场 QDII",
    "MEDIUM_GOV_POLICY_BOND": "中期国债/政策性金融债",
    "LONG_GOV_BOND": "长期国债",
    "SHORT_BOND": "短债",
    "DOMESTIC_GOLD_ETF": "境内黄金ETF",
    "MONEY_ULTRASHORT_CASH": "货基/超短债/现金",
}

_RECOMMENDED = {
    "version": VERSION,
    "top_level": {
        "GLOBAL_EQUITY": D("0.40"),
        "CNY_HIGH_QUALITY_BOND": D("0.35"),
        "GOLD": D("0.15"),
        "CASH_MANAGEMENT": D("0.10"),
    },
    "governance": {
        "normal_mode": "REBALANCE_ONLY_NO_FORECAST",
        "minor_review_years": "5",
        "framework_review_years": "10",
        "purchasing_power_review_years": "30",
    },
    "sub_allocation": {
        "GLOBAL_EQUITY": {
            "A_SHARE_BROAD": D("0.10"),
            "HK_CHINA_VALUE": D("0.05"),
            "US_BROAD_QDII": D("0.15"),
            "OTHER_DEVELOPED_QDII": D("0.07"),
            "OTHER_EMERGING_QDII": D("0.03"),
        },
        "CNY_HIGH_QUALITY_BOND": {
            "MEDIUM_GOV_POLICY_BOND": D("0.20"),
            "LONG_GOV_BOND": D("0.10"),
            "SHORT_BOND": D("0.05"),
        },
        "GOLD": {"DOMESTIC_GOLD_ETF": D("0.15")},
        "CASH_MANAGEMENT": {"MONEY_ULTRASHORT_CASH": D("0.10")},
    },
}


def recommended_blueprint():
    """Return a fresh copy of the recommended editable strategy."""
    return deepcopy(_RECOMMENDED)


def _normalized_mapping(values):
    return {str(k): number(v) for k, v in values.items()}


def validate_blueprint(values):
    """Validate top-level and leaf weights as absolute shares of total wealth.

    Leaf weights are expressed as shares of the whole portfolio, so each group's
    leaves must sum exactly to that group's top-level target.
    """
    if not isinstance(values, dict):
        raise ValueError("Strategy blueprint must be a mapping")
    top = _normalized_mapping(values.get("top_level", {}))
    sub_raw = values.get("sub_allocation", {})
    if set(top) != set(TOP_LEVEL_LABELS):
        raise ValueError("Strategy top-level buckets are incomplete")
    weights(top.values())
    if sum(top.values(),D(0)) != D(1):
        raise ValueError('Strategy top-level weights must sum exactly to 100%')
    if set(sub_raw) != set(top):
        raise ValueError("Strategy sub-allocation groups are incomplete")
    sub = {}
    for group, target in top.items():
        leaves = _normalized_mapping(sub_raw.get(group, {}))
        expected = {
            "GLOBAL_EQUITY": {"A_SHARE_BROAD", "HK_CHINA_VALUE", "US_BROAD_QDII", "OTHER_DEVELOPED_QDII", "OTHER_EMERGING_QDII"},
            "CNY_HIGH_QUALITY_BOND": {"MEDIUM_GOV_POLICY_BOND", "LONG_GOV_BOND", "SHORT_BOND"},
            "GOLD": {"DOMESTIC_GOLD_ETF"},
            "CASH_MANAGEMENT": {"MONEY_ULTRASHORT_CASH"},
        }[group]
        if set(leaves) != expected:
            raise ValueError(f"Strategy leaves are incomplete for {group}")
        if any(v < 0 or v > 1 for v in leaves.values()):
            raise ValueError("Strategy weight must be in [0,1]")
        if sum(leaves.values(), D(0)) != target:
            raise ValueError(f"Sub-allocation for {group} must sum to its top-level target")
        sub[group] = leaves
    governance = dict(_RECOMMENDED["governance"])
    governance.update({str(k): str(v) for k, v in (values.get("governance") or {}).items() if k in governance})
    if governance != _RECOMMENDED['governance']:
        raise ValueError('Long-term governance must remain 5/10/30 years and no forecast')
    return {
        "version": str(values.get("version") or VERSION),
        "governance": governance,
        "top_level": top,
        "sub_allocation": sub,
    }


def top_level_targets(values):
    return validate_blueprint(values)["top_level"]


def leaf_targets(values):
    valid = validate_blueprint(values)
    result = {}
    for leaves in valid["sub_allocation"].values():
        result.update(leaves)
    weights(result.values())
    return result


def serializable(values):
    valid = validate_blueprint(values)
    return {
        "version": valid["version"],
        "governance": dict(valid["governance"]),
        "top_level": {k: str(v) for k, v in valid["top_level"].items()},
        "sub_allocation": {
            group: {k: str(v) for k, v in leaves.items()}
            for group, leaves in valid["sub_allocation"].items()
        },
    }
