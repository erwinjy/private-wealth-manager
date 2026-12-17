"""Interactive detail pages reached from the Family Wealth Map."""
from __future__ import annotations

import json
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHeaderView, QHBoxLayout, QLabel, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from src.services.family_wealth_view_model import FamilyWealthViewModelBuilder, TARGETS
from src.services.fixed_assets import FixedAssetService
from src.services.portfolio_detail import PortfolioDetailService
from src.ui.widgets import money


def _value(value):
    return "UNKNOWN" if value is None else f"¥ {money(value)}"


class Breadcrumb(QWidget):
    def __init__(self, owner, title):
        super().__init__()
        layout = QHBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0)
        back = QPushButton("← 返回全景")
        back.setObjectName("quiet")
        back.clicked.connect(lambda: owner.go_page(8))
        layout.addWidget(back)
        crumb = QLabel(f"家庭财富全景  ›  {title}")
        crumb.setObjectName("subtitle")
        layout.addWidget(crumb); layout.addStretch()


class WealthModuleDetailPage(QWidget):
    def __init__(self, owner, definition):
        super().__init__(); self.owner = owner; self.definition = definition
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(16)
        layout.addWidget(Breadcrumb(owner, definition.name))
        hero = QFrame(); hero.setObjectName("moduleHero"); h = QHBoxLayout(hero)
        left = QVBoxLayout(); title = QLabel(definition.name); title.setObjectName("moduleTitle")
        self.amount = QLabel("UNKNOWN"); self.amount.setObjectName("moduleValue")
        left.addWidget(title); left.addWidget(self.amount); h.addLayout(left); h.addStretch()
        self.status = QLabel("UNKNOWN"); self.status.setObjectName("panoramaStatus"); h.addWidget(self.status)
        layout.addWidget(hero)
        metrics = QFrame(); metrics.setObjectName("panoramaDetail"); m = QHBoxLayout(metrics)
        self.target = QLabel(); self.weight = QLabel(); self.deviation = QLabel(); self.coverage = QLabel()
        for label, widget in (("目标占比", self.target), ("当前占比", self.weight),
                              ("偏离", self.deviation), ("数据质量", self.coverage)):
            box = QVBoxLayout(); box.addWidget(QLabel(label)); widget.setObjectName("detailValue"); box.addWidget(widget); m.addLayout(box)
        layout.addWidget(metrics)
        self.message = QLabel(); self.message.setWordWrap(True); self.message.setObjectName("moduleCopy")
        layout.addWidget(self.message); layout.addStretch()

    def refresh(self, _context):
        view = FamilyWealthViewModelBuilder(self.owner.db).build(self.owner.selected_day)
        node = next((n for n in view["nodes"] if n["module_id"] == self.definition.module_id), None)
        amount = node["amount"] if node else None
        target = TARGETS.get(self.definition.module_id)
        investable = view["investable_assets"]
        weight = amount / investable * 100 if amount is not None and investable else None
        self.amount.setText(_value(amount))
        self.status.setText(node["data_quality"] if node else "UNKNOWN")
        self.target.setText(f"{target}%" if target is not None else "未配置")
        self.weight.setText(f"{weight:.1f}%" if weight is not None else "UNKNOWN")
        self.deviation.setText(f"{weight-target:+.1f}%" if weight is not None and target is not None else "UNKNOWN")
        self.coverage.setText(view["data_quality"])
        if node and node["data_quality"] not in {"VERIFIED", "OFFICIAL"}:
            self.message.setText("资料尚未达到可执行金额门禁。可查看事实与状态，但系统不会据此生成具体买卖金额。")
        else:
            self.message.setText("本页金额来自统一 ViewModel。策略目标保持可编辑，任何建议仍需通过 IPS、覆盖率与估值门禁。")


class PortfolioModuleDetailPage(QWidget):
    """Sparse, evidence-first drill-down for cash and investment modules."""
    HEADERS = ["账户 / 组合 / 产品", "当前金额", "模块占比", "战略分类",
               "金额状态", "分类状态"]

    def __init__(self, owner, definition):
        super().__init__(); self.owner = owner; self.definition = definition; self.data = None
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(13)
        layout.addWidget(Breadcrumb(owner, definition.name))

        head = QHBoxLayout()
        title_box = QVBoxLayout()
        self.title = QLabel(definition.name); self.title.setObjectName("moduleTitle")
        self.amount = QLabel("UNKNOWN"); self.amount.setObjectName("moduleValue")
        title_box.addWidget(self.title); title_box.addWidget(self.amount)
        head.addLayout(title_box); head.addStretch()
        self.evidence = QLabel("尚无组合证据"); self.evidence.setObjectName("portfolioEvidence")
        self.evidence.setWordWrap(True); head.addWidget(self.evidence)
        layout.addLayout(head)

        line = QFrame(); line.setFrameShape(QFrame.Shape.HLine); line.setObjectName("hairline")
        layout.addWidget(line)
        metrics = QHBoxLayout(); metrics.setSpacing(34)
        self.weight = QLabel("UNKNOWN"); self.target = QLabel("未配置")
        self.deviation = QLabel("UNKNOWN"); self.target_state = QLabel("未配置")
        for label, widget in (("当前占比", self.weight), ("策略目标", self.target),
                              ("偏离", self.deviation), ("目标状态", self.target_state)):
            box = QVBoxLayout(); caption = QLabel(label); caption.setObjectName("detailMetricLabel")
            widget.setObjectName("detailMetricValue"); box.addWidget(caption); box.addWidget(widget)
            metrics.addLayout(box)
        metrics.addStretch(); layout.addLayout(metrics)

        self.segment_summary = QLabel("尚无分解")
        self.segment_summary.setObjectName("portfolioSegments"); self.segment_summary.setWordWrap(True)
        layout.addWidget(self.segment_summary)
        section = QLabel("资产构成"); section.setObjectName("sectionTitle"); layout.addWidget(section)
        self.tree = QTreeWidget(); self.tree.setObjectName("portfolioTree")
        self.tree.setColumnCount(len(self.HEADERS)); self.tree.setHeaderLabels(self.HEADERS)
        self.tree.setAlternatingRowColors(True); self.tree.setRootIsDecorated(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree.currentItemChanged.connect(lambda current, _previous: self.show_selected(current))
        self.tree.header().setStretchLastSection(False)
        for column in range(1, len(self.HEADERS)):
            self.tree.header().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.tree, 1)

        self.detail = QLabel("选择产品可查看来源金额、风格、风险等级、穿透说明和分类依据。")
        self.detail.setObjectName("portfolioProductDetail"); self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.detail)
        self.warning = QLabel(); self.warning.setObjectName("portfolioWarning"); self.warning.setWordWrap(True)
        layout.addWidget(self.warning)

    @staticmethod
    def _percent(value, total):
        return f"{value / total * 100:.2f}%" if value is not None and total else "UNKNOWN"

    def _row(self, parent, name, value, bucket="", amount_status="", classification_status="", payload=None):
        item = QTreeWidgetItem(parent, [name, _value(value), self._percent(value, self.data["amount"]),
                                        bucket, amount_status, classification_status])
        item.setData(0, Qt.ItemDataRole.UserRole, payload or {})
        return item

    def refresh(self, _context):
        data = PortfolioDetailService(self.owner.db).build(
            self.definition.module_id, day=self.owner.selected_day)
        self.data = data
        self.tree.clear()
        if data is None:
            view = FamilyWealthViewModelBuilder(self.owner.db).build(self.owner.selected_day)
            node = next((n for n in view["nodes"] if n["module_id"] == self.definition.module_id), None)
            self.amount.setText(_value(node["amount"] if node else None))
            self.evidence.setText("没有可下钻的组合 JSON 证据；金额仍来自统一账本。")
            self.segment_summary.setText("导入包含账户、组合和产品层级的资产 JSON 后可查看明细。")
            self.warning.setText("UNKNOWN：系统不会从产品名称猜测分类。")
            return
        self.title.setText(data["title"])
        self.amount.setText(_value(data["amount"]))
        self.evidence.setText(
            f"截至 {data['snapshot_date']}\n金额 {data['amount_status']} · "
            f"分类 {data['classification_status']} · 置信度 {data['confidence']}")
        self.weight.setText(f"{data['weight']:.2f}%" if data["weight"] is not None else "UNKNOWN")
        self.target.setText(f"{data['target_pct']}%" if data["target_pct"] is not None else "未配置")
        self.target_state.setText(
            "讨论方案 · 未生效" if data["target_status"] == "discussion_target_not_current_asset_fact"
            else data["target_status"])
        self.deviation.setText(
            f"{data['weight'] - data['target_pct']:+.2f}%" if
            data["weight"] is not None and data["target_pct"] is not None else "UNKNOWN")
        self.segment_summary.setText("    ".join(
            f"{row['name']}  {_value(row['value'])}  ({self._percent(row['value'], data['amount'])})"
            for row in data["segments"] if row["value"] is not None))
        for account in data["accounts"]:
            account_item = self._row(self.tree, account["name"], account["value"],
                                     amount_status=data["amount_status"],
                                     classification_status=data["classification_status"])
            for group in account["groups"]:
                group_item = self._row(account_item, group["name"], group["value"],
                                       amount_status=data["amount_status"],
                                       classification_status=data["classification_status"], payload=group)
                for product in group["products"]:
                    product_item = self._row(group_item, product["name"], product["value"],
                        product["bucket"], product["amount_status"], product["classification_status"], product)
                    for component in product["lookthrough"]:
                        self._row(product_item, "↳ " + component["name"], component["value"],
                                  "地区穿透", component["amount_status"],
                                  component["classification_status"], component)
        self.tree.expandAll()
        if self.tree.topLevelItemCount():
            first = self.tree.topLevelItem(0)
            candidate = first.child(0).child(0) if first.childCount() and first.child(0).childCount() else first
            self.tree.setCurrentItem(candidate)
        unknowns = list(data["unknowns"])
        if self.definition.module_id == "cash_management" and any("应急金" in item for item in unknowns):
            unknowns.insert(0, "当前仅能确认现金与短期资金，尚不能全部认定为家庭应急金。")
        self.warning.setText("待确认范围：" + "；".join(unknowns) if unknowns else "当前没有额外未知范围。")

    def show_selected(self, item):
        if item is None:
            return
        row = item.data(0, Qt.ItemDataRole.UserRole) or {}
        if "asset_class" not in row:
            self.detail.setText("该行是账户或父组合汇总；展开可查看具体产品与穿透桶。")
            return
        source = _value(row.get("source_value"))
        allocated = _value(row.get("value"))
        style = row.get("style") or "未提供"
        risk = row.get("risk_level") or "未提供"
        note = row.get("note") or "未提供补充说明"
        allocation_note = (f"；产品总额 {source}，本模块穿透金额 {allocated}"
                           if row.get("source_value") != row.get("value") else "")
        self.detail.setText(
            f"{row.get('name', item.text(0))}  ·  {row.get('bucket', '未分类')}{allocation_note}\n"
            f"风格：{style}    风险等级：{risk}\n"
            f"金额状态：{row.get('amount_status', 'UNKNOWN')}    "
            f"分类状态：{row.get('classification_status', 'UNKNOWN')}    "
            f"置信度：{row.get('confidence', 'UNKNOWN')}\n"
            f"分类依据：用户资产快照中的显式 asset_class / lookthrough；不按名称猜测。\n{note}")


class FixedAssetsPage(QWidget):
    TYPES = {"real_estate": "REAL_ESTATE", "vehicle": "VEHICLE",
             "camera_gear": "CAMERA_GEAR", "electronics": "ELECTRONICS"}

    def __init__(self, owner, definition):
        super().__init__(); self.owner = owner; self.definition = definition; self.rows = []
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(14)
        layout.addWidget(Breadcrumb(owner, definition.name))
        top = QHBoxLayout(); title = QLabel(f"{definition.name} · 固定资产"); title.setObjectName("moduleTitle")
        top.addWidget(title); top.addStretch()
        if definition.module_id == "real_estate":
            import_profile = QPushButton("导入 V2.1 茶东新村初始档案")
            import_profile.clicked.connect(self.import_reference_profile); top.addWidget(import_profile)
        layout.addLayout(top)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["资产", "当前估值", "合理区间", "快速出售", "状态", "更新时间"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.currentCellChanged.connect(lambda *_: self.show_selected())
        layout.addWidget(self.table, 1)
        detail = QFrame(); detail.setObjectName("panoramaDetail"); d = QVBoxLayout(detail)
        self.detail_title = QLabel("选择一项固定资产"); self.detail_title.setObjectName("detailTitle")
        self.detail = QLabel("估值来源、可比样本和修正项将在这里显示。")
        self.detail.setWordWrap(True); self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        d.addWidget(self.detail_title); d.addWidget(self.detail); layout.addWidget(detail)

    def import_reference_profile(self):
        answer = QMessageBox.question(self, "导入初始档案",
            "将把规范中明确给出的茶东新村资料写入当前账套，并标记为 MARKET_ESTIMATED / B-。\n不会标记为 VERIFIED。是否继续？")
        if answer == QMessageBox.StandardButton.Yes:
            FixedAssetService(self.owner.db).import_chadong_v21_profile()
            self.refresh({}); self.owner.refresh()

    def refresh(self, _context):
        kind = self.TYPES[self.definition.module_id]
        self.rows = [row for row in FixedAssetService(self.owner.db).assets(
            "personal", self.owner.selected_day, "CNY") if row["asset_type"] == kind]
        self.table.setRowCount(len(self.rows))
        for i, row in enumerate(self.rows):
            interval = (f"{_value(row['market_value_low'])} ～ {_value(row['market_value_high'])}"
                        if row["market_value_low"] is not None else "UNKNOWN")
            values = [row["name"], _value(row["market_value"]), interval,
                      _value(row["quick_sale_value"]),
                      f"{row['valuation_status']} / {row['confidence_grade']}",
                      row["valuation_as_of"] or "UNKNOWN"]
            for column, value in enumerate(values):
                self.table.setItem(i, column, QTableWidgetItem(value))
        if self.rows:
            self.table.setCurrentCell(0, 0); self.show_selected()
        else:
            self.detail_title.setText(f"尚未添加{self.definition.name}")
            self.detail.setText("UNKNOWN：没有资产档案或估值证据。系统不会猜测金额。")

    def show_selected(self):
        index = self.table.currentRow()
        if not 0 <= index < len(self.rows):
            return
        row = self.rows[index]
        self.detail_title.setText(row["name"])
        profile = "\n".join(f"{key}: {value}" for key, value in row["profile"].items()) or "尚无资产资料"
        sources = "、".join(row["valuation_sources"]) or "UNKNOWN"
        lock = f"\n人工锁定：{row['manual_override_reason']}" if row["manual_override"] else ""
        self.detail.setText(
            f"购入成本：{_value(row['purchase_cost'])}\n"
            f"正常出售净值：{_value(row['liquidation_value'])}\n"
            f"快速出售估值：{_value(row['quick_sale_value'])}\n"
            f"数据来源（{row['source_count']}）：{sources}{lock}\n\n资产资料\n{profile}")
