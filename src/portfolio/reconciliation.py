from dataclasses import dataclass
from decimal import Decimal


@dataclass
class ReconciliationResult:
    difference: Decimal
    difference_pct: Decimal
    status: str
    explanation: str


def reconcile(actual, estimated, normal=Decimal("0.001"), warning=Decimal("0.005"), amount_limit=Decimal("1000")):
    for value in (actual, estimated, normal, warning, amount_limit):
        if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
            raise ValueError("校准值必须是非负 Decimal")
    if normal > warning:
        raise ValueError("正常阈值必须小于警告阈值")
    difference = actual - estimated
    ratio = difference / max(actual, Decimal(1))
    if abs(ratio) > warning or abs(difference) > amount_limit:
        status, explanation = "NEEDS_RECONCILIATION", "可能发生交易、分红或组合调仓，请补充明细"
    elif abs(ratio) > normal:
        status, explanation = "SUGGESTED", "建议校准"
    else:
        status, explanation = "NORMAL", "正常时间/净值误差"
    return ReconciliationResult(difference, ratio, status, explanation)

