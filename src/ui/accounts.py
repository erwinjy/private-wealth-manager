from PySide6.QtCore import Qt, QTimer, QSize
from PySide6.QtGui import QIcon
from pathlib import Path
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QDialog, QLabel,
    QLineEdit, QComboBox, QPushButton, QDialogButtonBox, QMessageBox, QGridLayout, QFrame,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QStyledItemDelegate)
from src.services.institutions import institution_overview
from src.services.asset_categories import PRODUCT_TYPES, CATEGORIES, asset_overview
from src.services.liabilities import LiabilityService
from src.ui.widgets import MetricCard, money

KINDS = ["银行", "理财平台", "证券公司", "其他", "待分类"]
CURRENCIES = ["CNY", "USD", "HKD", "EUR", "JPY", "GBP", "AUD", "CAD", "SGD"]
INSTITUTIONS = {"银行": ["招商银行", "工商银行", "建设银行", "农业银行", "中国银行", "交通银行", "邮储银行", "平安银行"],
                "理财平台": ["支付宝 / 蚂蚁财富", "腾讯理财通", "京东金融"],
                "证券公司": ["中信证券", "华泰证券", "国泰海通", "东方财富证券"], "其他": [], "待分类": []}


class CategoryDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        combo = QComboBox(parent)
        combo.setEditable(True)
        combo.addItems(PRODUCT_TYPES)
        return combo

    def setEditorData(self, editor, index):
        editor.setCurrentText(index.data() or "未分类")

    def setModelData(self, editor, model, index):
        model.setData(index, editor.currentText())


class AccountDialog(QDialog):
    def __init__(self, ledger, account=None, parent=None):
        super().__init__(parent)
        self.ledger, self.account = ledger, account
        self.saved_id = None
        self.setWindowTitle("编辑账户归属" if account else "添加一个账户")
        self.setMinimumWidth(490)
        layout = QVBoxLayout(self)
        title = QLabel("告诉我，这笔钱放在哪里？")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        tip = QLabel("机构决定资产归属，产品类别在持仓中设置。无需填写完整银行卡号。")
        tip.setWordWrap(True)
        tip.setObjectName("subtitle")
        layout.addWidget(tip)
        form = QFormLayout()
        form.setSpacing(15)
        self.kind = QComboBox()
        self.kind.addItems(KINDS)
        self.platform = QComboBox()
        self.platform.setEditable(True)
        self.kind.currentTextChanged.connect(self.load_institutions)
        self.load_institutions(self.kind.currentText())
        self.name = QLineEdit()
        self.name.setPlaceholderText("例如：工资卡、日常理财、长期投资")
        self.type = QComboBox()
        self.type.addItems(["储蓄账户", "投资账户", "证券账户", "其他账户"])
        self.currency = QComboBox()
        self.currency.addItems(CURRENCIES)
        self.note = QLineEdit()
        self.note.setPlaceholderText("选填，例如：备用金专用")
        for label, widget in [("机构类型", self.kind), ("银行 / 平台", self.platform), ("账户名称", self.name),
                              ("账户用途", self.type), ("币种", self.currency), ("备注", self.note)]:
            form.addRow(label, widget)
        layout.addLayout(form)
        if account:
            self.kind.setCurrentText(account.institution_type)
            self.platform.setEditText(account.platform)
            self.name.setText(account.name)
            self.type.setCurrentText(account.account_type)
            self.currency.setCurrentText(account.currency)
            self.note.setText(account.note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存账户" if account else "添加账户")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def load_institutions(self, kind):
        self.platform.clear()
        self.platform.addItems(INSTITUTIONS[kind])
        if not INSTITUTIONS[kind]:
            self.platform.setEditText("")

    def save(self):
        values = dict(name=self.name.text(), platform=self.platform.currentText(),
                      institution_type=self.kind.currentText(), account_type=self.type.currentText(),
                      currency=self.currency.currentText(), note=self.note.text())
        try:
            if self.account:
                self.ledger.update_account(self.account.id, **values)
                self.saved_id = self.account.id
            else:
                self.saved_id = self.ledger.add_account(**values)
            self.accept()
        except ValueError as exc:
            QMessageBox.warning(self, "还差一点信息", str(exc))


class InstitutionsPage(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.columns = 3
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(20)
        welcome = QFrame()
        welcome.setObjectName("welcomePanel")
        intro = QHBoxLayout(welcome)
        copy = QVBoxLayout()
        title = QLabel("分散在不同地方的资产，在这里看清全貌。")
        title.setObjectName("sectionTitle")
        copy.addWidget(title)
        copy.addWidget(QLabel("平台看钱放在哪里，类型看钱投了什么。两个维度共用账户与持仓记录。"))
        intro.addLayout(copy, 1)
        add = QPushButton("＋ 添加账户")
        add.setObjectName("primary")
        add.clicked.connect(owner.new_account)
        intro.addWidget(add)
        layout.addWidget(welcome)
        self.home_actions = QFrame()
        self.home_actions.setObjectName("homeChoices")
        home = QVBoxLayout(self.home_actions)
        home.setContentsMargins(0, 18, 0, 8)
        home_title = QLabel("想从哪里开始？")
        home_title.setObjectName("sectionTitle")
        home.addWidget(home_title)
        home.addWidget(QLabel("先选一个角度，需要时再逐层查看账户和产品。"))
        choices = QHBoxLayout()
        self.platform_entry = QPushButton("按银行 / 平台查看\n看钱分别放在哪里")
        self.asset_entry = QPushButton("按资产类型查看\n看钱分别投了什么")
        self.liability_entry = QPushButton("负债与净资产\n看信用卡和贷款")
        icon_root = Path(__file__).with_name("assets")
        for entry, icon_name in ((self.platform_entry, "institution.svg"), (self.asset_entry, "allocation.svg"),
                                 (self.liability_entry, "liability.svg")):
            entry.setObjectName("dimensionCard")
            entry.setIcon(QIcon(str(icon_root / icon_name)))
            entry.setIconSize(QSize(56, 56))
            entry.setMinimumHeight(138)
            choices.addWidget(entry)
        self.platform_entry.clicked.connect(lambda: self.enter_view(0))
        self.asset_entry.clicked.connect(lambda: self.enter_view(1))
        self.liability_entry.clicked.connect(lambda: owner.go_page(7))
        home.addLayout(choices)
        layout.addWidget(self.home_actions)
        self.view_mode = "home"
        self.detail_controls = QWidget()
        detail_controls = QVBoxLayout(self.detail_controls)
        detail_controls.setContentsMargins(0, 0, 0, 0)
        trail = QHBoxLayout()
        self.back = QPushButton("‹  返回资产全景")
        self.back.setObjectName("quiet")
        self.back.clicked.connect(self.leave_view)
        self.detail_title = QLabel()
        self.detail_title.setObjectName("sectionTitle")
        trail.addWidget(self.back)
        trail.addWidget(self.detail_title)
        trail.addStretch()
        detail_controls.addLayout(trail)
        filters = QHBoxLayout()
        self.kind = QComboBox()
        self.kind.addItems(["全部"] + KINDS)
        self.platform = QComboBox()
        self.platform.addItem("全部机构")
        self.currency = QComboBox()
        self.currency.addItems(CURRENCIES)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索银行、平台或账户…")
        for label, widget in [("机构类型", self.kind), ("机构", self.platform), ("币种", self.currency)]:
            filters.addWidget(QLabel(label))
            filters.addWidget(widget)
        filters.addWidget(self.search, 1)
        detail_controls.addLayout(filters)
        layout.addWidget(self.detail_controls)
        cards = QHBoxLayout()
        self.total = MetricCard("最近核验资产合计", True)
        self.pnl = MetricCard("所选日收益")
        self.coverage = MetricCard("账户数据覆盖")
        self.liability = MetricCard("当前总负债")
        self.net_worth = MetricCard("当前净资产")
        for card in (self.total, self.liability, self.net_worth, self.pnl, self.coverage):
            cards.addWidget(card)
        layout.addLayout(cards)
        self.quality = QLabel()
        self.quality.setWordWrap(True)
        self.quality.setObjectName("subtitle")
        layout.addWidget(self.quality)
        self.dimension = QComboBox()
        self.dimension.addItems(["按银行 / 平台", "按资产类型"])
        self.asset_filter = QComboBox()
        self.asset_filter.addItems(["全部资产类型"] + list(CATEGORIES))
        self.asset_filter.setMinimumWidth(180)
        detail_controls.addWidget(self.asset_filter, 0, Qt.AlignmentFlag.AlignLeft)
        self.dimension.hide()
        layout.addWidget(self.dimension)
        self.asset_section = QWidget()
        asset_layout = QVBoxLayout(self.asset_section)
        asset_layout.setContentsMargins(0, 0, 0, 0)
        self.asset_summary = QTableWidget(0, 5)
        self.asset_summary.setHorizontalHeaderLabels(["资产大类", "已知金额", "已知明细占比", "平台数", "缺失金额条数"])
        self.asset_details = QTableWidget(0, 7)
        self.asset_details.setHorizontalHeaderLabels(["银行 / 平台", "账户", "产品", "资产大类", "细分类型", "金额", "核验日期"])
        for widget in (self.asset_summary, self.asset_details):
            widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            widget.setMinimumHeight(220)
            widget.setAlternatingRowColors(True)
            asset_layout.addWidget(widget)
        self.asset_note = QLabel()
        self.asset_note.setWordWrap(True)
        asset_layout.addWidget(self.asset_note)
        layout.addWidget(self.asset_section)
        self.platform_section = QWidget()
        platform_layout = QVBoxLayout(self.platform_section)
        platform_layout.setContentsMargins(0, 0, 0, 0)
        platform_layout.setSpacing(16)
        self.group_grid = QGridLayout()
        self.group_grid.setSpacing(14)
        platform_layout.addLayout(self.group_grid)
        title = QLabel("我的账户")
        title.setObjectName("sectionTitle")
        platform_layout.addWidget(title)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["银行 / 平台", "账户名称", "机构类型", "最近核验资产", "核验日期", "日收益", ""])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(225)
        self.table.setAlternatingRowColors(True)
        self.table.cellDoubleClicked.connect(self.open_row)
        platform_layout.addWidget(self.table)
        self.guide = QLabel("双击账户查看账本；点击“编辑”调整银行、平台及账户分类。")
        self.guide.setObjectName("subtitle")
        self.guide.setWordWrap(True)
        platform_layout.addWidget(self.guide)
        layout.addWidget(self.platform_section)
        layout.addStretch()
        for combo in (self.kind, self.platform, self.currency):
            combo.currentIndexChanged.connect(self.refresh)
        self.search.textChanged.connect(self.refresh)
        self.dimension.currentIndexChanged.connect(self.refresh)
        self.asset_filter.currentIndexChanged.connect(self.refresh)

    def enter_view(self, index):
        self.view_mode = "detail"
        self.dimension.setCurrentIndex(index)
        self.refresh()

    def leave_view(self):
        self.view_mode = "home"
        self.kind.setCurrentText("全部")
        self.platform.setCurrentText("全部机构")
        self.search.clear()
        self.refresh()

    def refresh(self, *args):
        previous = self.platform.currentText()
        self.platform.blockSignals(True)
        platforms = sorted({a.platform for a in self.owner.ledger.accounts()})
        self.platform.clear()
        self.platform.addItems(["全部机构"] + platforms)
        self.platform.setCurrentText(previous if previous in platforms else "全部机构")
        self.platform.blockSignals(False)
        result = institution_overview(self.owner.db, self.owner.selected_day, self.currency.currentText(),
                                      self.kind.currentText(), self.platform.currentText(), self.search.text())
        self.rows = result["rows"]
        by_asset = self.dimension.currentIndex() == 1
        home = self.view_mode == "home"
        self.home_actions.setVisible(home)
        self.detail_controls.setVisible(not home)
        self.pnl.setVisible(not home)
        self.coverage.setVisible(not home)
        self.quality.setVisible(not home)
        self.liability.setVisible(home)
        self.net_worth.setVisible(home)
        self.platform_section.setVisible(not home and not by_asset)
        self.asset_section.setVisible(not home and by_asset)
        self.asset_filter.setVisible(not home and by_asset)
        self.detail_title.setText("按资产类型查看" if by_asset else "按银行 / 平台查看")
        if by_asset:
            assets = asset_overview(self.owner.db, self.owner.selected_day, self.rows)
            chosen = self.asset_filter.currentText()
            groups = [g for g in assets["groups"] if chosen == "全部资产类型" or g["category"] == chosen]
            details = [r for r in assets["rows"] if chosen == "全部资产类型" or r["category"] == chosen]
            for widget, values in [(self.asset_summary, [[g["category"], money(g["value"]),
                    f'{g["percent"]:.1f}%' if g["percent"] is not None else "—", g["platforms"], g["missing"]] for g in groups]),
                    (self.asset_details, [[r["platform"], r["account"], r["name"], r["category"], r["subtype"], money(r["value"]), r["date"]] for r in details])]:
                widget.setRowCount(len(values))
                for i, row in enumerate(values):
                    for j, value in enumerate(row):
                        item = QTableWidgetItem(str(value))
                        item.setToolTip(str(value))
                        widget.setItem(i, j, item)
            self.asset_note.setText(f"已知分类明细合计 {money(assets['total'])} {self.currency.currentText()}；{assets['stale']} 条使用历史记录。"
                "占比基于全部已知明细，可能与账户总额不同；差额不自动归为现金。基金按产品类型归类，黄金基金仍计入基金。\n"
                + ("；".join(assets["warnings"]) or "可在导入确认表的资产类别中选择大类或细分类型。"))
        self.total.title.setText("最近核验资产合计 / " + self.currency.currentText())
        self.total.update_value(result["total"], "仅合计已知余额 · 不跨币种折算")
        debts = LiabilityService(self.owner.db).overview(self.owner.selected_day,self.currency.currentText())
        self.liability.update_value(debts["total"],f"{debts['known']} / {debts['accounts']} 笔已记录")
        net = result["total"]-debts["total"] if (result["total"] is not None and debts["total"] is not None
            and result["known"] == result["accounts"] and debts["known"] == debts["accounts"]) else None
        self.net_worth.update_value(net,"总资产 − 总负债；有账户缺失余额时为 UNKNOWN")
        self.pnl.update_value(result["pnl"], f"{result['pnl_known']} / {result['accounts']} 个账户有当日收益")
        self.coverage.value.setText(f"{result['known']} / {result['accounts']}")
        self.coverage.note.setText("已建档账户 / 当前筛选账户")
        self.quality.setText(
            f"按最近一次核验记录汇总；{result['stale']} 个账户使用历史余额。"
            "缺失账户不当作零，只有全部账户的所选日收益齐备才显示收益合计。")
        while self.group_grid.count():
            item = self.group_grid.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        for i, group in enumerate([] if by_asset else result["groups"]):
            card = QFrame()
            card.setObjectName("institutionCard")
            box = QVBoxLayout(card)
            box.setContentsMargins(20, 16, 20, 16)
            label = QLabel(group["platform"])
            label.setObjectName("sectionTitle")
            box.addWidget(label)
            box.addWidget(QLabel(f"{group['kind']}  ·  {group['accounts']} 个账户"))
            value = QLabel(money(group["balance"]))
            value.setObjectName("institutionValue")
            box.addWidget(value)
            status = f"{group['missing']} 个待建档" if group["missing"] else "余额均已记录"
            if group["stale"]:
                status += f" · {group['stale']} 个待更新"
            box.addWidget(QLabel(status))
            view = QPushButton("查看账户 →")
            view.clicked.connect(lambda checked=False, group=group: self.select_group(group))
            box.addWidget(view)
            self.group_grid.addWidget(card, i//self.columns, i%self.columns)
        self.table.setRowCount(len(self.rows))
        for i, row in enumerate(self.rows):
            for j, value in enumerate([row["platform"], row["name"], row["kind"], money(row["balance"]),
                                       row["date"] or "尚未建档", money(row["pnl"])]):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                self.table.setItem(i, j, item)
            actions = QWidget()
            buttons = QHBoxLayout(actions)
            buttons.setContentsMargins(3, 2, 3, 2)
            buttons.setSpacing(4)
            import_button = QPushButton("导入")
            import_button.setObjectName("compactAction")
            import_button.clicked.connect(lambda checked=False, aid=row["id"]: self.import_account(aid))
            edit = QPushButton("编辑")
            edit.setObjectName("compactAction")
            edit.clicked.connect(lambda checked=False, aid=row["id"]: self.owner.edit_account(aid))
            buttons.addWidget(import_button)
            buttons.addWidget(edit)
            self.table.setCellWidget(i, 6, actions)
            self.table.setRowHeight(i, 48)
        if not self.rows:
            self.guide.setText("还没有符合筛选条件的账户。添加账户后，就可以导入第一张截图。")
        else:
            self.guide.setText("双击账户进入明细，点击“编辑”更改机构分类。银行账户之间转账不会增加总资产，请及时校准双方余额。")

    def open_row(self, row, column):
        if column == 6:
            return
        self.owner.account.setCurrentIndex(self.owner.account.findData(self.rows[row]["id"]))
        self.owner.go_page(0)

    def select_group(self, group):
        self.kind.setCurrentText(group["kind"])
        self.platform.setCurrentText(group["platform"])

    def import_account(self, account_id):
        self.owner.account.setCurrentIndex(self.owner.account.findData(account_id))
        self.owner.go_page(1)
        self.owner.statusBar().showMessage("账户已选好，现在可以选择截图或直接填写资产", 8000)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        columns = max(2, min(4, self.width() // 260))
        if self.columns != columns:
            self.columns = columns
            QTimer.singleShot(0, self.refresh)
