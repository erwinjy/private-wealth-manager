"""Evidence-backed portfolio drill-down for Family Wealth Map modules.

The immutable portfolio JSON is the canonical hierarchy for this view. Ledger
snapshots remain the amount aggregation source; this service never guesses a
product class from its name and never turns look-through estimates into
independent user-confirmed holdings.
"""
from __future__ import annotations

from decimal import Decimal

from src.services.portfolio_snapshot import PortfolioSnapshotService


MODULE_TITLES = {
    "cash_management": "现金与短期资金",
    "equity_portfolio": "权益基金",
    "bond_portfolio": "债券投资",
    "gold": "黄金配置",
    "goal_retirement": "退休资产",
}

TARGET_KEYS = {
    "cash_management": "cash_short_term",
    "equity_portfolio": "equity_total",
    "bond_portfolio": "core_bond",
    "gold": "gold",
}

CLASS_LABELS = {
    "cash_short_term": "现金/短期资金",
    "china_equity": "中国权益",
    "overseas_equity": "海外权益",
    "core_bond": "核心债券",
    "gold": "黄金",
    "other_retirement_small": "退休资产",
    "mixed_china_equity_and_bond": "股债混合组合",
}

REGION_LABELS = {
    "US": "美国",
    "Europe": "欧洲",
    "Japan": "日本",
    "Emerging_markets": "新兴市场",
}


def _d(value):
    return Decimal(str(value)) if value is not None else None


def _allocation(product, module_id):
    """Return the amount allocated to a module and whether it is estimated."""
    kind = product.get("asset_class")
    value = _d(product.get("value_cny"))
    if module_id == "cash_management" and kind == "cash_short_term":
        return value, False, CLASS_LABELS[kind]
    if module_id == "equity_portfolio" and kind in {"china_equity", "overseas_equity"}:
        return value, False, CLASS_LABELS[kind]
    if module_id == "bond_portfolio" and kind == "core_bond":
        return value, False, CLASS_LABELS[kind]
    if module_id == "gold" and kind == "gold":
        return value, False, CLASS_LABELS[kind]
    if module_id == "goal_retirement" and kind == "other_retirement_small":
        return value, False, CLASS_LABELS[kind]
    look = product.get("lookthrough_value_cny") or {}
    if kind == "mixed_china_equity_and_bond":
        if module_id == "equity_portfolio" and "china_equity_or_active_bucket" in look:
            return _d(look["china_equity_or_active_bucket"]), True, "中国权益穿透"
        if module_id == "bond_portfolio" and "bond_bucket" in look:
            return _d(look["bond_bucket"]), True, "债券穿透"
    return None, False, ""


class PortfolioDetailService:
    def __init__(self, db):
        self.snapshots = PortfolioSnapshotService(db)

    def build(self, module_id, scope="personal", day=None):
        latest = self.snapshots.latest_payload(scope, day)
        if latest is None:
            return None
        payload = latest["payload"]
        evidence = latest["evidence"]
        total = _d(payload["portfolio_total_cny"])
        accounts = []
        module_total = Decimal(0)
        for account in payload.get("accounts") or []:
            groups = []
            account_total = Decimal(0)
            for item in account.get("items") or []:
                source_products = item.get("subitems") or [item]
                products = []
                group_total = Decimal(0)
                for product in source_products:
                    allocated, estimated_amount, bucket = _allocation(product, module_id)
                    if allocated is None:
                        continue
                    regions = []
                    region_values = product.get("lookthrough_value_cny") or {}
                    if product.get("asset_class") == "overseas_equity":
                        ordered_regions = ([key for key in REGION_LABELS if key in region_values] +
                                           [key for key in region_values if key not in REGION_LABELS])
                        for key in ordered_regions:
                            value = region_values[key]
                            regions.append({
                                "name": REGION_LABELS.get(key, key),
                                "value": _d(value),
                                "amount_status": "ESTIMATED",
                                "classification_status": evidence["classification_status"],
                            })
                    products.append({
                        "name": str(product.get("name") or "未命名产品"),
                        "value": allocated,
                        "source_value": _d(product.get("value_cny")),
                        "bucket": bucket,
                        "asset_class": product.get("asset_class") or "UNKNOWN",
                        "style": product.get("style") or "",
                        "risk_level": product.get("risk_level") or "",
                        "note": product.get("note") or "",
                        "amount_status": "ESTIMATED" if estimated_amount else evidence["totals_status"],
                        "classification_status": evidence["classification_status"],
                        "confidence": evidence["confidence"],
                        "lookthrough": regions,
                    })
                    group_total += allocated
                if products:
                    group_name = str(item.get("name") or "未命名组合") if item.get("subitems") else "直接持有"
                    direct = next((row for row in groups if row["name"] == "直接持有"), None)
                    if group_name == "直接持有" and direct is not None:
                        direct["source_value"] += _d(item.get("value_cny")) or Decimal(0)
                        direct["value"] += group_total
                        direct["products"].extend(products)
                    else:
                        groups.append({
                            "name": group_name,
                            "source_value": _d(item.get("value_cny")),
                            "value": group_total,
                            "products": products,
                        })
                    account_total += group_total
            if groups:
                accounts.append({"name": account["platform"], "value": account_total, "groups": groups})
                module_total += account_total

        look = payload.get("lookthrough_summary") or {}
        summary_key = {
            "cash_management": "cash_short_term_cny",
            "equity_portfolio": "equity_total_cny",
            "bond_portfolio": "core_bond_cny",
            "gold": "gold_cny",
            "goal_retirement": "other_retirement_small_cny",
        }.get(module_id)
        expected = _d(look.get(summary_key)) if summary_key else None
        if expected is not None and module_total != expected:
            raise ValueError(f"{MODULE_TITLES.get(module_id, module_id)}明细与穿透汇总不一致")

        segments = []
        if module_id == "equity_portfolio":
            for key, label in (("china_equity_cny", "中国权益"),
                               ("overseas_equity_cny", "海外权益")):
                if key in look:
                    segments.append({"name": label, "value": _d(look[key])})
        elif module_id == "cash_management":
            segments = [
                {"name": "账户现金/活期", "value": sum((
                    p["value"] for a in accounts for g in a["groups"] for p in g["products"]
                    if p["name"] == "活期"), Decimal(0))},
                {"name": "货币基金/现金管理", "value": sum((
                    p["value"] for a in accounts for g in a["groups"] for p in g["products"]
                    if p["name"] != "活期"), Decimal(0))},
            ]
        elif expected is not None:
            segments = [{"name": MODULE_TITLES.get(module_id, module_id), "value": expected}]

        strategy = payload.get("strategy_reference_under_discussion") or {}
        target = (strategy.get("major_asset_target_pct") or {}).get(TARGET_KEYS.get(module_id))
        target_status = strategy.get("status") or "NOT_CONFIGURED"
        if target is None:
            target_status = "NOT_CONFIGURED"
        return {
            "module_id": module_id,
            "title": MODULE_TITLES.get(module_id, module_id),
            "amount": expected if expected is not None else module_total,
            "portfolio_total": total,
            "weight": ((expected if expected is not None else module_total) / total * 100
                       if total else None),
            "target_pct": _d(target),
            "target_status": target_status,
            "amount_status": evidence["totals_status"],
            "classification_status": evidence["classification_status"],
            "confidence": evidence["confidence"],
            "snapshot_date": evidence["snapshot_date"],
            "accounts": accounts,
            "segments": segments,
            "unknowns": payload.get("scope_exclusions_or_unknowns") or [],
            "diagnostics": payload.get("current_diagnostic_notes") or [],
        }
