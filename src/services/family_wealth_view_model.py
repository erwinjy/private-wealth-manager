"""One read model for the interactive Family Wealth Map."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal

from src.services.asset_categories import asset_overview
from src.services.financial_truth import FinancialTruthService
from src.services.fixed_assets import FixedAssetService
from src.services.institutions import institution_overview
from src.services.liabilities import LiabilityService
from src.services.portfolio_snapshot import PortfolioSnapshotService


@dataclass(frozen=True)
class WealthNode:
    node_id: str
    title: str
    subtitle: str
    node_type: str
    module_id: str
    amount: Decimal | None
    amount_status: str
    risk_status: str
    data_quality: str
    confidence: str
    updated_at: str | None
    target_pct: Decimal | None = None
    target_status: str = "NOT_CONFIGURED"
    click_action: str = "OPEN_MODULE"
    hover_summary: str = ""
    badge: str = ""
    icon_or_art_region: str = ""
    is_enabled: bool = True


TARGETS = {"equity_portfolio": Decimal("40"), "bond_portfolio": Decimal("35"),
           "gold": Decimal("15"), "cash_management": Decimal("10")}

TARGET_KEYS = {"equity_portfolio": "equity_total", "bond_portfolio": "core_bond",
               "gold": "gold", "cash_management": "cash_short_term"}


def _sum(rows, predicate):
    selected = [row["value"] for row in rows if row.get("value") is not None and predicate(row)]
    return sum(selected, Decimal(0)) if selected else None


class FamilyWealthViewModelBuilder:
    """Build UI facts without letting the canvas classify or calculate money."""
    def __init__(self, db):
        self.db = db

    def build(self, as_of, scope="personal", currency="CNY", *, knowledge_as_of=None):
        cutoff = str(as_of)
        day = cutoff[:10]
        institutions = institution_overview(self.db, day, currency, scope=scope)
        asset_rows = asset_overview(self.db, day, institutions["rows"])["rows"]
        truth = FinancialTruthService(self.db).view(
            scope, cutoff, currency, knowledge_as_of=knowledge_as_of)
        liabilities = LiabilityService(self.db).overview(day, currency, scope=scope)
        fixed_assets = FixedAssetService(self.db).assets(scope, day, currency)
        portfolio_evidence = PortfolioSnapshotService(self.db).latest(scope, day)

        equity = _sum(asset_rows, lambda r: r.get("category") == "股票" or
                      r.get("subtype") in {"股票基金", "指数基金", "QDII基金"})
        bonds = _sum(asset_rows, lambda r: r.get("category") == "债券与债权" or
                     r.get("subtype") in {"债券基金", "短债"})
        gold = _sum(asset_rows, lambda r: r.get("category") == "黄金与贵金属" or
                    r.get("subtype") == "黄金基金")
        by_fixed_type = {}
        for row in fixed_assets:
            if row["market_value"] is not None:
                by_fixed_type[row["asset_type"]] = by_fixed_type.get(row["asset_type"], Decimal(0)) + row["market_value"]

        values = {
            "cash_management": truth["cash"], "insurance": _sum(asset_rows, lambda r: r.get("category") == "保险"),
            "education": None, "real_estate": by_fixed_type.get("REAL_ESTATE"), "retirement": None,
            "equity_portfolio": equity, "bond_portfolio": bonds, "gold": gold,
            "vehicle": by_fixed_type.get("VEHICLE"), "camera_gear": by_fixed_type.get("CAMERA_GEAR"),
            "electronics": by_fixed_type.get("ELECTRONICS"),
            "mortgage": liabilities.get("loans"), "credit_card": liabilities.get("cards"),
        }
        if portfolio_evidence:
            # The immutable JSON evidence preserves the user's explicit
            # look-through totals. It takes precedence over broad product-type
            # grouping, while amount and classification status remain separate.
            look = portfolio_evidence.get("lookthrough") or {}
            evidence_values = {
                "cash_management": look.get("cash_short_term_cny"),
                "equity_portfolio": look.get("equity_total_cny"),
                "bond_portfolio": look.get("core_bond_cny"),
                "gold": look.get("gold_cny"),
                "retirement": look.get("other_retirement_small_cny"),
            }
            for key, value in evidence_values.items():
                if value is not None:
                    values[key] = value
        definitions = [
            ("cash", "现金与短期资金", "应急金认定需单独确认", "ASSET", "cash_management", "安全底座"),
            ("insurance", "保险保障", "家庭保障记录", "PROTECTION", "insurance", "安全底座"),
            ("education", "教育金", "教育目标与长期定投", "GOAL", "goal_education", "生活与责任"),
            ("housing", "住房安居", "住宅与居住责任", "FIXED_ASSET", "real_estate", "生活与责任"),
            ("retirement", "退休生活", "已记录退休资产与长期目标", "GOAL", "goal_retirement", "生活与责任"),
            ("equity", "权益基金", "中国与海外权益组合", "INVESTMENT", "equity_portfolio", "增长与传承"),
            ("bond", "债券投资", "核心债券与组合穿透", "INVESTMENT", "bond_portfolio", "增长与传承"),
            ("gold", "黄金配置", "黄金与贵金属配置", "INVESTMENT", "gold", "增长与传承"),
            ("vehicle", "车辆", "家庭车辆估值", "FIXED_ASSET", "vehicle", "固定资产"),
            ("camera", "摄影器材", "高价值摄影器材", "FIXED_ASSET", "camera_gear", "固定资产"),
        ]
        fixed_by_module = {"real_estate": "REAL_ESTATE", "vehicle": "VEHICLE", "camera_gear": "CAMERA_GEAR"}
        fixed_lookup = {kind: [r for r in fixed_assets if r["asset_type"] == kind]
                        for kind in set(fixed_by_module.values())}
        nodes = []
        investable = truth["investable_financial_assets"]
        for node_id, title, subtitle, node_type, module_id, badge in definitions:
            value = values.get(module_id)
            if module_id == "goal_retirement":
                value = values.get("retirement")
            status = truth["status"] if value is not None else "UNKNOWN"
            amount_status = status
            if (value is not None and portfolio_evidence and
                    module_id in set(TARGETS) | {"goal_retirement"}):
                amount_status = portfolio_evidence["totals_status"]
                status = portfolio_evidence["classification_status"]
            confidence = "—"
            updated_at = day if value is not None else None
            if module_id in fixed_by_module and fixed_lookup.get(fixed_by_module[module_id]):
                evidence = fixed_lookup[fixed_by_module[module_id]]
                status = max((r["valuation_status"] for r in evidence),
                             key=lambda s: {"VERIFIED": 0, "OFFICIAL": 1, "MARKET_EVIDENCE_HIGH": 2,
                                            "MARKET_EVIDENCE": 3, "MARKET_ESTIMATED": 4,
                                            "ESTIMATED": 5, "ESTIMATED_MODEL": 6, "STALE": 7,
                                            "UNKNOWN": 8}.get(s, 9))
                confidence = max((r["confidence_grade"] for r in evidence),
                                 key=lambda s: {"A": 0, "A-": 1, "B+": 2, "B": 3, "B-": 4, "C": 5, "D": 6}.get(s, 9))
                updated_at = max((r["valuation_as_of"] for r in evidence if r["valuation_as_of"]), default="")
            target = TARGETS.get(module_id)
            target_status = "DEFAULT_REFERENCE" if target is not None else "NOT_CONFIGURED"
            strategy = (portfolio_evidence or {}).get("strategy_reference") or {}
            target_key = TARGET_KEYS.get(module_id)
            strategy_target = (strategy.get("major_asset_target_pct") or {}).get(target_key)
            if strategy_target is not None:
                target = Decimal(str(strategy_target))
                target_status = strategy.get("status") or "NOT_CONFIGURED"
            effective_subtitle = subtitle
            if target is not None:
                prefix = "讨论目标" if target_status == "discussion_target_not_current_asset_fact" else "参考目标"
                effective_subtitle = f"{prefix} {target}%"
            current_pct = value / investable * 100 if target is not None and value is not None and investable else None
            hover = f"当前：{value if value is not None else 'UNKNOWN'} {currency}"
            if target is not None:
                hover += f" · 目标：{target}%"
                if current_pct is not None:
                    hover += f" · 偏离：{current_pct-target:+.1f}%"
            hover += f" · 金额：{amount_status} · 分类：{status} · 更新：{updated_at or 'UNKNOWN'}"
            nodes.append(asdict(WealthNode(node_id, title, effective_subtitle, node_type, module_id,
                value, amount_status, "NORMAL" if value is not None else "REVIEW_REQUIRED",
                status, confidence, updated_at, target_pct=target, target_status=target_status,
                hover_summary=hover, badge=badge,
                icon_or_art_region=node_id)))

        alerts = []
        if truth["missing"]:
            alerts.append(f"{len(truth['missing'])} 项财务事实缺失")
        if truth["suspense"]:
            alerts.append(f"{len(truth['suspense'])} 项待对账差异")
        snapshot_unknowns = portfolio_evidence["unknowns"] if portfolio_evidence else []
        liabilities_known = not any("负债" in item for item in snapshot_unknowns)
        if not liabilities_known:
            alerts.append("负债范围尚未提供，不能据此认定完整净资产")
        complete_net_worth = truth["net_worth"] if not truth["missing"] and liabilities_known else None
        data_quality = truth["status"]
        if portfolio_evidence and portfolio_evidence["classification_status"] != "VERIFIED":
            data_quality = "REVIEW_REQUIRED"
        return {
            "net_worth": complete_net_worth,
            "display_total": (portfolio_evidence["portfolio_total"] if portfolio_evidence
                              else complete_net_worth),
            "coverage_label": ("已记录金融资产" if portfolio_evidence and not liabilities_known
                               else "家庭净资产"),
            "financial_assets": truth["financial_assets"],
            "non_financial_assets": truth["non_financial_assets"],
            "liabilities": truth["liabilities"] + truth["payables"],
            "receivables": truth["receivables"],
            "investable_assets": truth["investable_financial_assets"],
            "nodes": nodes, "alerts": alerts, "action_required": bool(alerts),
            "data_quality": data_quality, "updated_at": day,
            "portfolio_evidence": portfolio_evidence,
            "platforms": [g["platform"] for g in institutions["groups"] if g.get("platform")],
            "cards": liabilities.get("cards", Decimal(0)), "loans": liabilities.get("loans", Decimal(0)),
            "truth": truth,
        }
