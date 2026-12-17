import csv
import json
import os
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from PySide6.QtCore import Qt, QDate, QThread, Signal, Slot, QTimer
from PySide6.QtGui import QPixmap, QKeySequence, QShortcut, QFontDatabase, QFont, QAction
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFrame, QLabel, QPushButton, QHBoxLayout,
    QVBoxLayout, QListWidget, QStackedWidget, QComboBox, QDateEdit, QFileDialog,
    QTableWidget, QTableWidgetItem, QHeaderView, QLineEdit, QPlainTextEdit,
    QTextEdit, QCheckBox, QMessageBox, QInputDialog, QSplitter, QScrollArea,
    QAbstractItemView, QDialog, QFormLayout, QDialogButtonBox, QMenu, QDockWidget)
from sqlalchemy import select
from src.models.entities import ImportRecord, Instrument, Position, TransactionEvent
from src.services.ledger import LedgerService, SUMMARY_FIELDS, current_holdings
from src.services.valuation import estimate
from src.importers.screenshot_importer import ScreenshotImporter
from src.recognition.ocr import PaddleOCRAdapter
from src.market.providers import CachedProvider, CSVProvider
from src.ai.context import ContextBuilder
from src.ai.ollama import OllamaAdapter
from src.ui.widgets import MetricCard, LineChart, AllocationChart, money
from src.ui.style import STYLE
from src.ui.accounts import AccountDialog, InstitutionsPage, PRODUCT_TYPES
from src.ui.liabilities import LiabilitiesPage
from src.ui.experience import AnimatedStack, WealthExperiencePage, STYLE_OPTIONS
from src.ui.core_settings import CoreSettingsPage
from src.ui.action_center import ActionCenterPage
from src.ui.automation import AutomationPage
from src.ui.module_registry import create_default_router
from src.ui.ai_assistant import CorrectionDrawer

FIELD_NAMES = {"total_asset": "真实总资产", "daily_pnl": "当日收益", "cumulative_pnl": "累计收益", "cash": "现金余额"}
POSITION_KEYS = ["name", "code", "type", "market_value", "quantity", "daily_pnl", "holding_pnl", "return_pct"]
POSITION_LABELS = ["产品名称", "基金代码", "资产类别", "持有金额", "持有份额", "当日收益", "持有收益", "收益率 %", "置信度"]


class Worker(QThread):
    success = Signal(object)
    failure = Signal(str)

    def __init__(self, operation, parent=None):
        super().__init__(parent)
        self.operation = operation

    def run(self):
        try:
            self.success.emit(self.operation())
        except Exception as exc:
            self.failure.emit(str(exc))


def button(text, callback, primary=False):
    widget = QPushButton(text)
    if primary:
        widget.setObjectName("primary")
    widget.clicked.connect(callback)
    return widget


def table(headers, editable=False):
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    widget.verticalHeader().setVisible(False)
    widget.setAlternatingRowColors(True)
    widget.setShowGrid(False)
    widget.verticalHeader().setDefaultSectionSize(38)
    widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widget.setMinimumHeight(180)
    if not editable:
        widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    return widget


def fill_table(widget, rows):
    widget.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            item = QTableWidgetItem("—" if value is None else str(value))
            item.setToolTip("—" if value is None else str(value))
            widget.setItem(i, j, item)


def panel(title):
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(22, 18, 22, 18)
    label = QLabel(title)
    label.setObjectName("sectionTitle")
    layout.addWidget(label)
    return frame, layout


class MainWindow(QMainWindow):
    def __init__(self, db):
        super().__init__()
        # The offscreen Qt platform has no system font database on Windows.
        if not QFontDatabase.families():
            font_root = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
            for filename in ("msyh.ttc", "msyhbd.ttc"):
                if (font_root / filename).exists():
                    QFontDatabase.addApplicationFont(str(font_root / filename))
            QApplication.instance().setFont(QFont("Microsoft YaHei UI", 10))
        self.db, self.ledger = db, LedgerService(db)
        # RC4: all UI data access goes through ApplicationServices, never raw sessions.
        from src.application.services.application_services import ApplicationServices
        self.app = ApplicationServices(db)
        self.worker = None
        self.pending_ids = []
        self.adapter = PaddleOCRAdapter(db.path.parent / "models")
        live_label = " · Codex 实时版" if os.environ.get("PWM_LIVE_MODE") == "1" else ""
        self.setWindowTitle("私人财富管家 · V1.0 RC3 · PWOS V2.4.2 · UI V2.2" + live_label)
        self.resize(1420, 930)
        self.setMinimumSize(1080, 760)
        self.setStyleSheet(STYLE)
        self.setAcceptDrops(True)
        root = QWidget()
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # V2.1 keeps a narrow, always-visible first-level navigation. Mature
        # secondary tools remain reachable from the top actions and menus.
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(116)
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(8, 24, 8, 18)
        brand = QLabel("财富\n地图")
        brand.setObjectName("brand")
        brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(brand)
        side.addSpacing(18)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.page_order = [8, 6, 9, 0, 4, 7, 5]
        self.nav.addItems(["首页", "资产", "规划", "账本", "报告", "家庭", "设置"])
        side.addWidget(self.nav)
        footer = QLabel("● 本地")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(footer)
        outer.addWidget(self.sidebar)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(30, 22, 30, 16)
        header = QHBoxLayout()
        titles = QVBoxLayout()
        self.page_title = QLabel("家庭财富全景")
        self.page_title.setObjectName("pageTitle")
        self.page_subtitle = QLabel("用一张图看清安全、责任、增长与传承。")
        self.page_subtitle.setObjectName("subtitle")
        titles.addWidget(self.page_title)
        titles.addWidget(self.page_subtitle)
        header.addLayout(titles)
        header.addStretch()

        self.add_quick_button = button("+ 添加", self.show_add_menu)
        self.json_quick_button = button("导入资产 JSON", self.import_portfolio_snapshot)
        self.json_quick_button.setToolTip("导入家庭资产快照；系统会先预览，确认后才写入本地账本")
        self.upload_quick_button = button("上传", self.quick_upload)
        self.phone_quick_button = button("手机传图 / 扫码", self.phone_transfer)
        self.search_quick_button = button("搜索", self.global_search)
        self.ai_quick_button = button("AI 管家", self.toggle_ai_drawer)
        self.menu_quick_button = button("功能", self.toggle_sidebar)
        for quick in (self.add_quick_button, self.json_quick_button, self.upload_quick_button, self.phone_quick_button,
                      self.search_quick_button, self.ai_quick_button, self.menu_quick_button):
            quick.setObjectName("topAction")
            header.addWidget(quick)

        self.account = QComboBox()
        self.account.setMinimumWidth(150)
        self.reload_accounts()
        header.addWidget(self.account)
        self.account_button = button("＋ 账户", self.new_account)
        header.addWidget(self.account_button)
        self.day = QDateEdit(QDate.currentDate())
        self.day.setCalendarPopup(True)
        self.day.setDisplayFormat("yyyy-MM-dd")
        self.day.setMaximumDate(QDate.currentDate())
        header.addWidget(self.day)
        layout.addLayout(header)
        layout.addSpacing(10)
        self.pages = AnimatedStack()
        layout.addWidget(self.pages)
        outer.addWidget(content, 1)
        self.setCentralWidget(root)
        self.ai_dock = QDockWidget("", self)
        self.ai_dock.setObjectName("aiDock")
        self.ai_dock.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea)
        self.ai_dock.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        self.ai_dock.setTitleBarWidget(QWidget())
        self.ai_drawer = CorrectionDrawer(self)
        self.ai_drawer.refreshRequested.connect(self.refresh)
        self.ai_dock.setWidget(self.ai_drawer)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.ai_dock)
        self.ai_dock.setMinimumWidth(380); self.ai_dock.setMaximumWidth(430)
        self.ai_dock.hide()
        self.create_dashboard()
        self.create_import()
        self.create_holdings()
        self.create_history()
        self.create_analysis()
        self.create_settings()
        self.institutions_page = InstitutionsPage(self)
        institution_scroll = QScrollArea()
        institution_scroll.setWidgetResizable(True)
        institution_scroll.setWidget(self.institutions_page)
        self.pages.addWidget(institution_scroll)
        self.liabilities_page = LiabilitiesPage(self)
        liability_scroll = QScrollArea(); liability_scroll.setWidgetResizable(True); liability_scroll.setWidget(self.liabilities_page)
        self.pages.addWidget(liability_scroll)
        self.experience_page = WealthExperiencePage(self)
        self.pages.addWidget(self.experience_page)
        self.core_settings_page = CoreSettingsPage(self)
        self.pages.addWidget(self.core_settings_page)
        self.action_center_page = ActionCenterPage(self)
        self.pages.addWidget(self.action_center_page)
        self.automation_page = AutomationPage(self)
        self.pages.addWidget(self.automation_page)
        self.wealth_router = create_default_router(self)
        self.pages.reduce_motion = self.ledger.settings().get("reduce_motion", "false") == "true"
        self.nav.currentRowChanged.connect(self.change_page)
        self.account.currentIndexChanged.connect(self.account_changed)
        self.day.dateChanged.connect(self.refresh)
        self.go_page(8)
        self.paste_shortcut = QShortcut(QKeySequence.StandardKey.Paste, self)
        self.paste_shortcut.activated.connect(self.paste)
        self.ai_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        self.ai_shortcut.activated.connect(self.toggle_ai_drawer)
        self.ai_confirm_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        self.ai_confirm_shortcut.activated.connect(self.ai_drawer.confirm)
        self.escape_shortcut = QShortcut(QKeySequence("Escape"), self)
        self.escape_shortcut.activated.connect(lambda: self.ai_dock.hide() if self.ai_dock.isVisible() else None)
        self.refresh()
        self.auto_timer = QTimer(self)
        self.auto_timer.timeout.connect(self.auto_estimate)
        self.auto_timer.start(60000)

    @property
    def account_id(self):
        return self.account.currentData()

    @property
    def selected_day(self):
        return self.day.date().toString("yyyy-MM-dd")

    def reload_accounts(self):
        selected = self.account.currentData()
        self.account.blockSignals(True)
        self.account.clear()
        for account in self.ledger.accounts():
            self.account.addItem(f"{account.platform} · {account.name}", account.id)
        if selected is not None and self.account.findData(selected) >= 0:
            self.account.setCurrentIndex(self.account.findData(selected))
        self.account.blockSignals(False)

    def new_account(self):
        if self.worker and self.worker.isRunning():
            self.statusBar().showMessage("请等待当前任务完成后再添加账户")
            return
        dialog = AccountDialog(self.ledger, parent=self)
        if dialog.exec():
            self.reload_accounts()
            self.account.setCurrentIndex(self.account.findData(dialog.saved_id))
            self.refresh()
            self.statusBar().showMessage("账户已添加，下一步可以导入截图建立账本", 8000)

    def edit_account(self, account_id):
        account = next(a for a in self.ledger.accounts() if a.id == account_id)
        dialog = AccountDialog(self.ledger, account, self)
        if dialog.exec():
            self.reload_accounts()
            self.refresh()
            self.statusBar().showMessage("账户归属已更新，资产和历史记录保留", 6000)

    def add_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(18)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        self.pages.addWidget(scroll)
        return layout

    def change_page(self, index):
        if index < 0 or index >= len(self.page_order):
            return
        index = self.page_order[index]
        self._show_standard_page(index)

    def _show_standard_page(self, index):
        self.pages.setCurrentIndex(index)
        titles = ["账户总览", "导入与校准", "产品与持仓", "资产轨迹", "组合解读", "偏好设置", "资产账户", "负债管理", "家庭财富全景", "核心配置与状态", "决策记录与复盘", "自动采集与对账"]
        subtitles = [
            "查看账户与机构来源。", "把截图、账单或分享信息快速变成可核验数据。", "查看真实持仓与资金事件。",
            "观察长期净资产与估值变化。", "用确定性指标理解收益与风险。", "只保留必要的偏好和本地设置。",
            "按平台和资产类型查看家庭资产。", "集中管理信用卡、贷款与其他负债。", "用一张图看清安全、责任、增长与传承。",
            "管理数据源、IPS、模型和系统状态。", "记录建议、决定和后续复盘。", "让邮件、账单和数据源尽可能自动进入系统。"
        ]
        self.page_title.setText(titles[index])
        self.page_subtitle.setText(subtitles[index])
        show_context = index not in (6, 7, 8)
        self.account.setVisible(show_context)
        self.account_button.setVisible(show_context)
        self.day.setVisible(index != 8)
        self.menu_quick_button.setVisible(index != 8)

    def go_page(self, index):
        if index in self.page_order:
            row = self.page_order.index(index)
            if self.nav.currentRow() == row:
                self._show_standard_page(index)
            else:
                self.nav.setCurrentRow(row)
        else:
            self._show_standard_page(index)

    def show_module_page(self, page, title, subtitle):
        self.pages.setCurrentWidget(page)
        self.page_title.setText(title)
        self.page_subtitle.setText(subtitle)
        self.account.setVisible(False)
        self.account_button.setVisible(False)
        self.day.setVisible(True)
        self.menu_quick_button.setVisible(True)

    def toggle_sidebar(self):
        self.sidebar.setVisible(not self.sidebar.isVisible())

    def toggle_ai_drawer(self):
        self.ai_dock.setVisible(not self.ai_dock.isVisible())
        if self.ai_dock.isVisible():
            self.ai_drawer.prompt.setFocus()

    def import_portfolio_snapshot(self, path=None):
        # QPushButton/QAction may pass a boolean checked value. Treat it like
        # the ordinary interactive entry point, while allowing drag/drop and
        # the general upload picker to forward an explicit JSON path.
        if not isinstance(path, (str, os.PathLike)):
            path, _ = QFileDialog.getOpenFileName(
                self, "选择个人资产快照", "", "资产快照 JSON (*.json)")
        if not path:
            return
        try:
            from src.services.portfolio_snapshot import PortfolioSnapshotService
            service = PortfolioSnapshotService(self.db)
            preview = service.preview(path)
            unknowns = "\n".join("• " + item for item in preview["unknowns"][:5]) or "• 无"
            answer = QMessageBox.question(self, "确认导入个人资产快照",
                f"日期：{preview['snapshot_date']}\n"
                f"账户：{preview['account_count']} 个\n"
                f"金融资产合计：¥ {preview['total']:,.2f}\n\n"
                "账户总额与显式持仓将标为 USER_CONFIRMED；组合穿透分类仍为 ESTIMATED。\n"
                "当前未知范围：\n" + unknowns + "\n\n确认写入当前本地账本？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
            result = service.import_file(path, confirmed=True)
            self.reload_accounts(); self.refresh()
            self.statusBar().showMessage(
                "资产快照已存在，未重复导入。" if result["duplicate"] else
                f"已导入 {len(result['account_ids'])} 个账户；穿透分类保留 ESTIMATED。", 10000)
        except Exception as exc:
            self.error("资产快照导入失败：" + str(exc))

    def show_add_menu(self):
        menu = QMenu(self)
        actions = [
            ("添加账户", self.new_account),
            ("导入个人资产快照 JSON", self.import_portfolio_snapshot),
            ("导入资产截图", lambda: self.go_page(1)),
            ("手机传图 / 扫码", self.phone_transfer),
            ("记录交易 / 现金流", lambda: self.go_page(2)),
            ("添加或管理负债", lambda: self.go_page(7)),
            ("自动采集与对账", lambda: self.go_page(11)),
        ]
        for label, callback in actions:
            item = QAction(label, menu)
            item.triggered.connect(callback)
            menu.addAction(item)
        menu.exec(self.add_quick_button.mapToGlobal(self.add_quick_button.rect().bottomLeft()))

    def quick_upload(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "上传到私人财富管家", "",
            "资产 JSON、图片或正式账单 (*.json *.png *.jpg *.jpeg *.bmp *.webp *.csv);;资产快照 JSON (*.json);;图片 (*.png *.jpg *.jpeg *.bmp *.webp);;支付宝 / 微信正式账单 (*.csv)"
        )
        if not paths:
            return
        image_paths = [p for p in paths if Path(p).suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp", ".webp"}]
        csv_paths = [p for p in paths if Path(p).suffix.lower() == ".csv"]
        json_paths = [p for p in paths if Path(p).suffix.lower() == ".json"]
        for path in json_paths:
            self.import_portfolio_snapshot(path)
        if image_paths:
            self.import_images(image_paths)
        if csv_paths:
            self.go_page(11)
            imported = 0
            for path in csv_paths:
                imported += len(self.automation_page.collect_bill_path(path))
            self.statusBar().showMessage(f"正式账单已读取 {imported} 行；请核对待入账记录。", 8000)

    def global_search(self):
        query, ok = QInputDialog.getText(self, "全局搜索", "搜索账户、平台、产品或代码：")
        query = query.strip()
        if not ok or not query:
            return
        matches = []
        needle = query.casefold()
        # RC4: read through ApplicationService, never raw session.
        accounts = self.app.wealth.list_accounts()
        instruments = self.app.portfolio.list_instruments()
        for row in accounts:
            text = f"{row.platform} {row.name}"
            if needle in text.casefold():
                matches.append(f"账户 · {row.platform} · {row.name}")
        for row in instruments:
            text = f"{row.name} {row.code or ''} {row.type or ''}"
            if needle in text.casefold():
                matches.append(f"产品 · {row.name}" + (f" · {row.code}" if row.code else ""))
        if matches:
            QMessageBox.information(self, "搜索结果", "\n".join(matches[:40]) + ("\n…" if len(matches) > 40 else ""))
        else:
            QMessageBox.information(self, "搜索结果", "没有找到匹配记录。")

    def create_dashboard(self):
        layout = self.add_page()
        cards = QHBoxLayout()
        self.total_card = MetricCard("已核验总资产  /  CNY", True)
        self.pnl_card = MetricCard("当日收益")
        self.estimate_card = MetricCard("理论估值  /  ESTIMATED")
        for card in (self.total_card, self.pnl_card, self.estimate_card):
            cards.addWidget(card)
        layout.addLayout(cards)
        self.quality_label = QLabel()
        self.quality_label.setWordWrap(True)
        layout.addWidget(self.quality_label)
        middle = QHBoxLayout()
        frame, inner = panel("资产轨迹")
        legend = QLabel("● 已核验真实值     ┄ 理论估值")
        legend.setObjectName("subtitle")
        inner.addWidget(legend)
        self.dashboard_chart = LineChart()
        inner.addWidget(self.dashboard_chart)
        middle.addWidget(frame, 3)
        frame, inner = panel("资产配置")
        self.allocation_chart = AllocationChart()
        inner.addWidget(self.allocation_chart)
        self.allocation_note = QLabel("按最近持仓证据计算")
        self.allocation_note.setObjectName("subtitle")
        self.allocation_note.setWordWrap(True)
        inner.addWidget(self.allocation_note)
        middle.addWidget(frame, 2)
        layout.addLayout(middle)
        frame, inner = panel("今天的账本")
        self.overview_note = QLabel()
        self.overview_note.setWordWrap(True)
        inner.addWidget(self.overview_note)
        actions = QHBoxLayout()
        actions.addWidget(button("＋ 导入截图 / 校准资产", lambda: self.go_page(1), True))
        actions.addWidget(button("导入行情 CSV", self.load_market))
        actions.addWidget(button("生成所选日估值", self.make_estimate))
        actions.addStretch()
        inner.addLayout(actions)
        layout.addWidget(frame)
        layout.addStretch()

    def create_import(self):
        layout = self.add_page()
        steps = QHBoxLayout()
        for title, copy in [("1  选对账户", "在右上角选择资金所在的银行或平台"),
                            ("2  放入截图", "支持拖放、粘贴，也可以手动填写"),
                            ("3  核对后保存", "确认金额和日期，再写入真实账本")]:
            step = QFrame()
            step.setObjectName("welcomePanel")
            step_layout = QVBoxLayout(step)
            heading = QLabel(title)
            heading.setObjectName("sectionTitle")
            step_layout.addWidget(heading)
            detail = QLabel(copy)
            detail.setWordWrap(True)
            step_layout.addWidget(detail)
            steps.addWidget(step)
        layout.addLayout(steps)
        frame, inner = panel("从一张截图开始")
        note = QLabel("拖入多张截图，或 Ctrl+V 粘贴图片 / afwealth 分享链接。截图始终先预览，确认后才入账。")
        note.setWordWrap(True)
        inner.addWidget(note)
        actions = QHBoxLayout()
        actions.addWidget(button("选择截图", self.choose_images, True))
        actions.addWidget(button("粘贴", self.paste))
        actions.addWidget(button("加载待确认记录", self.load_pending))
        actions.addWidget(button("手机收件箱", self.phone_inbox))
        actions.addWidget(button("清空本次表单", self.clear_import))
        actions.addStretch()
        inner.addLayout(actions)
        self.import_status = QLabel("尚未选择截图。也可直接填写下方表单，建立人工核验记录。")
        self.import_status.setWordWrap(True)
        inner.addWidget(self.import_status)
        layout.addWidget(frame)
        frame, inner = panel("这些是识别到的信息，请帮忙核对一下")
        top = QHBoxLayout()
        self.preview = QLabel("原图预览")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(180, 190)
        self.preview.setMaximumWidth(245)
        preview_layout = QVBoxLayout()
        self.preview_choice = QComboBox()
        self.preview_choice.currentIndexChanged.connect(self.show_preview)
        preview_layout.addWidget(self.preview_choice)
        preview_layout.addWidget(self.preview)
        preview_layout.addWidget(button("放大原图", self.enlarge_preview))
        top.addLayout(preview_layout)
        fields_layout = QVBoxLayout()
        self.fields_table = table(["字段", "金额（可修改）", "识别置信度 / 来源"], True)
        fill_table(self.fields_table, [(FIELD_NAMES[k], "", "人工填写") for k in SUMMARY_FIELDS])
        for row in range(4):
            for col in (0, 2):
                self.fields_table.item(row, col).setFlags(Qt.ItemFlag.ItemIsEnabled)
        fields_layout.addWidget(self.fields_table)
        fields_layout.addWidget(QLabel("空白表示未知，不等于零。收益率按百分数填写，例如 2.5 表示 2.5%。"))
        top.addLayout(fields_layout, 1)
        inner.addLayout(top)
        self.positions_table = table(POSITION_LABELS, True)
        from src.ui.accounts import CategoryDelegate
        self.positions_table.setItemDelegateForColumn(2, CategoryDelegate(self.positions_table))
        self.positions_table.setMinimumHeight(235)
        inner.addWidget(self.positions_table)
        actions = QHBoxLayout()
        actions.addWidget(button("＋ 产品", self.add_position))
        actions.addWidget(button("移除选中行", self.remove_position))
        actions.addStretch()
        self.complete_check = QCheckBox("这是完整持仓清单（替代此前清单）")
        actions.addWidget(self.complete_check)
        inner.addLayout(actions)
        self.confirm_check = QCheckBox("我已核对所选账户、日期及全部金额；识别错误已修正")
        inner.addWidget(self.confirm_check)
        inner.addWidget(button("核对好了，保存到我的账本", self.confirm_import, True))
        layout.addWidget(frame)
        frame, inner = panel("分享链接 · 仅解析与存档")
        self.link_input = QLineEdit()
        self.link_input.setPlaceholderText("afwealth://platformapi/startApp?...")
        inner.addWidget(self.link_input)
        self.link_product = QComboBox()
        inner.addWidget(self.link_product)
        inner.addWidget(button("解析 / 存档 / 关联", self.parse_link))
        self.link_result = QPlainTextEdit()
        self.link_result.setReadOnly(True)
        self.link_result.setMaximumHeight(150)
        inner.addWidget(self.link_result)
        layout.addWidget(frame)

    def create_holdings(self):
        layout = self.add_page()
        self.holding_note = QLabel()
        self.holding_note.setWordWrap(True)
        layout.addWidget(self.holding_note)
        self.holdings_table = table(["产品 / 代码", "类别", "持有金额", "份额", "当日收益", "证据日期", "状态"])
        layout.addWidget(self.holdings_table)
        actions = QHBoxLayout()
        actions.addWidget(button("校准持仓 / 填写份额", self.edit_holdings, True))
        actions.addWidget(button("记录交易 / 外部现金流", self.transaction_dialog))
        actions.addStretch()
        layout.addLayout(actions)
        layout.addWidget(QLabel("交易事件用于收益计算与审计；不会自动改写已核验快照。成交后请补充截图或确认新的持仓。"))
        self.transactions_table = table(["日期", "类型", "金额", "来源", "状态"])
        layout.addWidget(self.transactions_table)
        layout.addStretch()

    def create_history(self):
        layout = self.add_page()
        layout.addWidget(QLabel("实线为已核验资产，虚线为理论估值。同日展示最新版本；旧版本保留在 SQLite 审计账本。"))
        frame, inner = panel("历史资产")
        self.history_chart = LineChart()
        inner.addWidget(self.history_chart)
        layout.addWidget(frame)
        self.history_table = table(["日期", "账本", "总资产", "日收益", "累计收益", "现金", "真实－估值"])
        layout.addWidget(self.history_table)
        layout.addWidget(button("导出历史 CSV", self.export_history))
        layout.addStretch()

    def create_analysis(self):
        layout = self.add_page()
        self.strategy_summary=QLabel();self.strategy_summary.setWordWrap(True);layout.addWidget(self.strategy_summary)
        from src.ui.core_settings import IPSWizard
        layout.addWidget(button('修改核心投资策略 / IPS',lambda: (IPSWizard(self).exec(),self.refresh())))
        self.risk_summary = QLabel()
        self.risk_summary.setWordWrap(True)
        layout.addWidget(self.risk_summary)
        self.contribution_table = table(["产品", "当日收益", "占组合日收益贡献"])
        layout.addWidget(self.contribution_table)
        self.cashflows_check = QCheckBox("确认历史区间内所有外部现金流均已录入，用于 XIRR")
        self.cashflows_check.toggled.connect(self.refresh)
        layout.addWidget(self.cashflows_check)
        actions = QHBoxLayout()
        actions.addWidget(button("生成本地 AI 日报", self.generate_ai, True))
        actions.addWidget(button("导出计算上下文 JSON", self.export_context))
        actions.addStretch()
        layout.addLayout(actions)
        self.ai_output = QTextEdit()
        self.ai_output.setReadOnly(True)
        self.ai_output.setMinimumHeight(310)
        self.ai_output.setPlainText("AI 默认关闭。上方指标由代码计算，不依赖模型。\n启用后，仅发送此账户的结构化计算上下文到本机 Ollama。")
        online_note = QLabel("股票日线与基金 NAV 可在“核心配置”连接 Tushare；研究新闻 Provider 尚未配置时为 DISCONNECTED。AI 不会把旧数据或估算数据冒充实时事实。")
        online_note.setWordWrap(True)
        online_note.setObjectName("subtitle")
        layout.addWidget(online_note)
        layout.addWidget(self.ai_output)
        layout.addStretch()

    def create_settings(self):
        layout = self.add_page()
        values = self.ledger.settings()
        frame, inner = panel("数据与分析")
        form = QFormLayout()
        self.settings_fields = {}
        for key, label in [
            ("normal_threshold", "正常偏差率（0.001 = 0.10%）"),
            ("warning_threshold", "警告偏差率（0.005 = 0.50%）"),
            ("amount_threshold", "金额警告阈值（按各账户币种）"),
            ("ollama_url", "本机 Ollama 地址"),
            ("ollama_model", "模型名称（7B / 14B）")]:
            edit = QLineEdit(values[key])
            self.settings_fields[key] = edit
            form.addRow(label, edit)
        self.ai_enabled = QCheckBox("启用本地 AI（需自行安装 Ollama 和模型）")
        self.ai_enabled.setChecked(values["ai_enabled"] == "true")
        form.addRow(self.ai_enabled)
        self.ocr_enabled = QCheckBox("启用 PaddleOCR 截图识别")
        self.ocr_enabled.setChecked(values["ocr_enabled"] == "true")
        form.addRow(self.ocr_enabled)
        self.provider_choice = QComboBox()
        self.provider_choice.addItems(["CSV", "TUSHARE"])
        self.provider_choice.setCurrentText(values["market_provider"] if values["market_provider"] in {"CSV","TUSHARE"} else "CSV")
        form.addRow("行情来源", self.provider_choice)
        self.auto_enabled = QCheckBox("应用运行时，行情齐备后自动生成每日估值")
        self.auto_enabled.setChecked(values.get("auto_estimate", "true") == "true")
        form.addRow(self.auto_enabled)
        self.home_style_choice = QComboBox()
        for code, label in STYLE_OPTIONS:
            self.home_style_choice.addItem(label, code)
        self.home_style_choice.setCurrentIndex(0)
        self.home_style_choice.setEnabled(False)
        form.addRow("首页布局", self.home_style_choice)
        self.reduce_motion = QCheckBox("减少界面过渡动画")
        self.reduce_motion.setChecked(values.get("reduce_motion", "false") == "true")
        form.addRow(self.reduce_motion)
        inner.addLayout(form)
        inner.addWidget(button("保存设置", self.save_settings, True))
        layout.addWidget(frame)
        frame, inner = panel("隐私与本地数据")
        privacy = QLabel("SQLite、原始截图、识别结果和审计记录均保存在本机。\n"
                         "没有云端同步和自动交易。Ollama 地址限制为本机，默认不发送数据。\n"
                         "PaddleOCR 首次使用可能下载模型；截图由本机引擎处理。\n"
                         "数据库与截图目前未加密，请使用受保护的 Windows 用户目录或磁盘。\n\n"
                         f"数据目录：{self.db.path.parent}")
        privacy.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        privacy.setWordWrap(True)
        inner.addWidget(privacy)
        inner.addWidget(button("导入行情 CSV 到本地缓存", self.load_market))
        inner.addWidget(button("备份数据库", self.backup_database))
        layout.addWidget(frame)
        layout.addStretch()

    def account_changed(self):
        self.clear_import()
        self.cashflows_check.setChecked(False)
        self.ai_output.setPlainText("账户已切换，请重新生成分析。")
        self.refresh()

    def refresh(self, *args):
        if not hasattr(self, "history_table") or self.account_id is None:
            return
        try:
            context = ContextBuilder(self.db).build(self.account_id, self.selected_day,
                                                    self.cashflows_check.isChecked())
            if hasattr(self, "institutions_page"):
                self.institutions_page.refresh()
            if hasattr(self, "liabilities_page"):
                self.liabilities_page.refresh()
            if hasattr(self, "experience_page"):
                self.experience_page.refresh()
            if hasattr(self, "wealth_router"):
                self.wealth_router.refresh_active()
            if hasattr(self, "automation_page"):
                self.automation_page.refresh()
            selected_account = next(a for a in self.ledger.accounts() if a.id == self.account_id)
            self.total_card.title.setText("已核验总资产 / " + selected_account.currency)
            self.context = context
            self.total_card.update_value(context["verified_total_asset"],
                                         f"VERIFIED · {context['verified_date'] or '尚未建档'}")
            self.pnl_card.update_value(context["verified_daily_pnl"], "所选日期的核验收益 · 缺失不补零")
            if context["verified_daily_pnl"] is None and context.get("estimated_daily_pnl") is not None:
                self.pnl_card.update_value(context["estimated_daily_pnl"], "ESTIMATED · 资产差额扣除已录入外部现金流")
            self.estimate_card.update_value(context["estimated_total_asset"],
                                           f"独立估值账本 · {context['estimated_date'] or '等待行情'}")
            stale = context["data_quality"]["account_stale"]
            self.quality_label.setText("● 数据新鲜度：" + ("历史数据，请补充所选日截图" if stale else
                ("已核验所选日期" if context["verified_date"] else "等待首次建档")) +
                "   ｜   " + context["reconciliation_explanation"])
            self.overview_note.setText(
                f"真实 / 理论差额：{money(context['reconciliation_difference'])} {selected_account.currency}\n"
                "完成一次完整持仓建档后，日常可用总览短截图校准。行情估值不会自动补造交易。")
            self.allocation_chart.set_data(context["allocation"])
            self.allocation_note.setText(
                "持仓证据日期：" + ("、".join(context["data_quality"]["holdings_dates"]) or "尚无数据") +
                ("；含历史值，请校准" if context["data_quality"]["stale_holdings"] else "") +
                ("；清单未确认完整" if not context["data_quality"]["holdings_complete"] else ""))
            history = self.ledger.history(self.account_id)
            series = []
            for status, color in [("VERIFIED", "#247054"), ("ESTIMATED", "#c2a05e")]:
                series.append((status, color, [(r.captured_at, float(r.total_asset) if r.total_asset is not None else None)
                                              for r in history if r.verification_status == status and r.captured_at <= self.selected_day]))
            self.dashboard_chart.set_series(series)
            self.history_chart.set_series(series)
            daily_values = {}
            for row in history:
                daily_values.setdefault(row.captured_at, {})[row.verification_status] = row.total_asset
            differences = {d: values["VERIFIED"]-values["ESTIMATED"] for d, values in daily_values.items()
                           if values.get("VERIFIED") is not None and values.get("ESTIMATED") is not None}
            fill_table(self.history_table, [(r.captured_at, r.verification_status, money(r.total_asset),
                       money(r.daily_pnl), money(r.cumulative_pnl), money(r.cash),
                       money(differences.get(r.captured_at))) for r in reversed(history) if r.captured_at <= self.selected_day])
            # RC4: read holdings and transactions through ApplicationService.
            holdings_detail = self.app.portfolio.get_holdings_detail(self.account_id, self.selected_day)
            holdings, complete = holdings_detail["holdings"], holdings_detail["complete"]
            rows = []
            self.link_product.clear()
            self.link_product.addItem("仅存档（不关联产品）", None)
            instruments = self.app.portfolio.list_instruments()
            inst_by_id = {inst.id: inst for inst in instruments}
            for iid, (holding, observed) in holdings.items():
                instrument = inst_by_id.get(iid)
                if instrument is None:
                    continue
                rows.append((instrument.name + (f" / {instrument.code}" if instrument.code else ""),
                    instrument.type, money(holding.market_value), str(holding.quantity) if holding.quantity is not None else "未知",
                    money(holding.daily_pnl) if observed == self.selected_day else "—", observed, "VERIFIED"))
                self.link_product.addItem(instrument.name, iid)
            fill_table(self.holdings_table, rows)
            self.holding_note.setText(("已确认完整持仓清单。" if complete else "持仓覆盖范围尚未确认，估值总额暂不可生成。") +
                " 各行显示自身证据日期，历史金额不作为今日金额。")
            events = self.app.portfolio.list_transaction_events(self.account_id)
            fill_table(self.transactions_table, [(e.occurred_at, e.event_type, money(e.amount), e.source, "已确认") for e in events])
            fill_table(self.contribution_table, [(r["name"], money(r["daily_pnl"]),
                f"{Decimal(r['contribution']):.2%}" if r["contribution"] is not None else "不可计算")
                for r in context["contributors"]])
            metrics = context["risk_metrics"]
            from src.services.strategy_view import strategy_summary
            self.strategy_summary.setText(strategy_summary(self.db,self.account_id,self.selected_day))
            fmt = lambda v: "样本不足 / 不适用" if v is None else f"{v:.2%}"
            sharpe = f"{metrics['sharpe']:.2f}" if metrics["sharpe"] is not None else "样本不足 / 不适用"
            self.risk_summary.setText(
                f"最大回撤：{fmt(metrics['max_drawdown'])}    年化波动：{fmt(metrics['annualized_volatility'])}    "
                f"Sharpe：{sharpe}\n"
                f"样本区间：{metrics['start'] or '—'} 至 {metrics['end'] or '—'}（{metrics['samples']} 个收益样本）\n"
                f"{metrics['reason']}\n"
                f"XIRR：{fmt(float(context['xirr']['value'])) if context['xirr']['value'] is not None else context['xirr']['reason']}\n"
                "收益率为简单日收益口径（非 TWR）；请完整记录外部现金流。产品贡献不覆盖缺失数据。")
        except Exception as exc:
            self.error(str(exc))

    def error(self, text):
        QMessageBox.warning(self, "请核对", text)

    def busy(self, operation, callback, message):
        if self.worker and self.worker.isRunning():
            self.statusBar().showMessage("已有任务正在处理，请稍候")
            return
        self.statusBar().showMessage(message)
        self.account.setEnabled(False)
        self.day.setEnabled(False)
        self.pages.setEnabled(False)
        self.nav.setEnabled(False)
        self.worker = Worker(operation, self)
        self._worker_callback = callback
        self.worker.success.connect(self.worker_success)
        self.worker.failure.connect(self.error)
        self.worker.finished.connect(self.worker_finished)
        self.worker.start()

    @Slot(object)
    def worker_success(self, result):
        try:
            self._worker_callback(result)
        except Exception as exc:
            self.error(str(exc))

    @Slot()
    def worker_finished(self):
        self.account.setEnabled(True)
        self.day.setEnabled(True)
        self.pages.setEnabled(True)
        self.nav.setEnabled(True)
        self.statusBar().showMessage("处理完成", 6000)

    def choose_images(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "选择账户截图", "", "Images (*.png *.jpg *.jpeg *.bmp *.webp)")
        if paths:
            self.import_images(paths)

    def import_images(self, paths):
        self.go_page(1)
        account_id = self.account_id
        enabled = self.ledger.settings()["ocr_enabled"] == "true"
        class Manual:
            def recognize(self, path):
                raise RuntimeError("OCR 已关闭，请手工填写可见字段")
        adapter = self.adapter if enabled else Manual()
        def operation():
            importer = ScreenshotImporter(self.db, adapter)
            return [importer.import_file(p, account_id) for p in paths]
        self.busy(operation, self.imported, "正在本地识别截图…首次运行可能需要下载 OCR 模型")

    def imported(self, results):
        ids = [rid for rid, duplicate in results]
        self.load_records(ids)
        duplicates = sum(duplicate for _, duplicate in results)
        self.statusBar().showMessage(f"处理 {len(results)} 张截图；{duplicates} 张重复截图未重复入账", 10000)

    def load_pending(self):
        # RC4: read pending import records through ApplicationService.
        records = self.app.imports.list_pending(self.account_id)
        records = [r for r in records if json.loads(r.raw_json).get("suggested_date", self.selected_day) == self.selected_day]
        ids = [r.id for r in records]
        needs_ocr = any(r.status == "RECEIVED" for r in records)
        if not ids:
            self.import_status.setText("当前账户和日期没有待确认截图；其他手机截图可在“手机收件箱”查看。")
        elif needs_ocr:
            self.recognize_phone_records(ids)
        else:
            self.load_records(ids)

    def phone_transfer(self):
        if self.worker and self.worker.isRunning():
            self.statusBar().showMessage("请等待当前识别任务完成后开启手机传图")
            return
        from src.ui.mobile_dialog import PhoneTransferDialog
        dialog = PhoneTransferDialog(self)
        dialog.exec()
        if dialog.open_inbox:
            self.phone_inbox()

    def phone_inbox(self):
        if self.worker and self.worker.isRunning():
            self.statusBar().showMessage("请等待当前识别任务完成")
            return
        from src.ui.mobile_dialog import PhoneInboxDialog
        dialog = PhoneInboxDialog(self)
        if dialog.exec() and dialog.selected_ids:
            self.account.setCurrentIndex(self.account.findData(dialog.account_id))
            self.day.setDate(QDate.fromString(dialog.day, "yyyy-MM-dd"))
            self.go_page(1)
            self.recognize_phone_records(dialog.selected_ids)

    def recognize_phone_records(self, ids):
        enabled = self.ledger.settings()["ocr_enabled"] == "true"
        class Manual:
            def recognize(self, path):
                raise RuntimeError("OCR 已关闭，请根据原图手工填写")
        importer = ScreenshotImporter(self.db, self.adapter if enabled else Manual())
        def complete(results):
            self.load_records([rid for rid, _ in results])
            self.import_status.setText("手机截图已载入。请核对所选账户、日期和金额，再确认保存。\n" + self.import_status.text())
        self.busy(lambda: [importer.recognize_record(rid) for rid in ids], complete, "正在识别手机截图…")

    def load_records(self, ids):
        self.clear_import()
        positions = {}
        errors, summaries = [], {}
        # RC4: read import records through ApplicationService.
        for rid in ids:
            record = self.app.imports.get(rid)
            if record is None:
                errors.append(f"记录 {rid} 不存在")
                continue
            if record.status == "CONFIRMED":
                errors.append(f"记录 {rid} 已确认，已跳过")
                continue
            self.pending_ids.append(rid)
            data = json.loads(record.raw_json)
            if data.get("error"):
                errors.append(data["error"])
            for k, value in data.get("fields", {}).items():
                if k in summaries and summaries[k]["value"] != value["value"]:
                    errors.append(f"{FIELD_NAMES.get(k,k)} 在多张截图中不一致，请核对后采用正确值")
                summaries[k] = value
            for row in data.get("positions", []):
                name = row["name"]["value"]
                if name in positions:
                    for key, value in row.items():
                        if key in positions[name] and positions[name][key]["value"] != value["value"]:
                            errors.append(f"{name} 的 {key} 存在冲突，请核对")
                    positions[name].update(row)
                else:
                    positions[name] = row
            original = data.get("original_path")
            if original and Path(original).exists():
                self.preview_choice.addItem(f"截图 {rid}", original)
        for i, key in enumerate(SUMMARY_FIELDS):
            f = summaries.get(key)
            if f:
                self.fields_table.item(i, 1).setText(f["value"])
                self.fields_table.item(i, 1).setToolTip(f"原图坐标: {f.get('source_bbox')}")
                self.fields_table.item(i, 2).setText(f"{f['confidence']:.0%}" + (" · 需重点核验" if f["confidence"] < .85 else " · 待确认"))
        for p in positions.values():
            self.add_position()
            row = self.positions_table.rowCount()-1
            confidences = []
            for col, key in enumerate(POSITION_KEYS):
                if key in p:
                    self.positions_table.item(row, col).setText(p[key]["value"])
                    self.positions_table.item(row, col).setToolTip(f"置信度 {p[key]['confidence']:.0%} / 原图坐标 {p[key].get('source_bbox')}")
                    confidences.append(p[key]["confidence"])
            self.positions_table.item(row, 8).setText(f"{min(confidences):.0%} · 待确认" if confidences else "人工填写")
        self.import_status.setText(f"待确认 {len(self.pending_ids)} 张截图。原图预览显示最后一张，字段悬停可见坐标。\n" + "\n".join(errors))

    def clear_import(self):
        if not hasattr(self, "fields_table"):
            return
        self.pending_ids = []
        self.preview_choice.clear()
        for row in range(4):
            self.fields_table.item(row, 1).setText("")
            self.fields_table.item(row, 1).setToolTip("")
            self.fields_table.item(row, 2).setText("人工填写")
        self.positions_table.setRowCount(0)
        self.complete_check.setChecked(False)
        self.confirm_check.setChecked(False)
        self.preview.clear()
        self.preview.setText("原图预览")
        self.import_status.setText("填写可见字段；空白代表未知。")

    def show_preview(self, *args):
        path = self.preview_choice.currentData()
        if path:
            self.preview.setPixmap(QPixmap(path).scaled(230, 230, Qt.AspectRatioMode.KeepAspectRatio,
                                                       Qt.TransformationMode.SmoothTransformation))
            self.preview.setToolTip(path)

    def enlarge_preview(self):
        path = self.preview_choice.currentData()
        if not path:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("原始截图 · 可滚动核对")
        dialog.resize(750, 800)
        layout = QVBoxLayout(dialog)
        scroll = QScrollArea()
        label = QLabel()
        pixmap = QPixmap(path)
        if pixmap.width() > 690:
            pixmap = pixmap.scaledToWidth(690, Qt.TransformationMode.SmoothTransformation)
        label.setPixmap(pixmap)
        scroll.setWidget(label)
        layout.addWidget(scroll)
        dialog.exec()

    def add_position(self):
        row = self.positions_table.rowCount()
        self.positions_table.insertRow(row)
        for col in range(9):
            self.positions_table.setItem(row, col, QTableWidgetItem("未分类" if col == 2 else "人工填写" if col == 8 else ""))

    def remove_position(self):
        for row in sorted({i.row() for i in self.positions_table.selectedIndexes()}, reverse=True):
            self.positions_table.removeRow(row)

    def confirm_import(self):
        if not self.confirm_check.isChecked():
            self.error("请先核对表单，并勾选人工确认")
            return
        fields = {key: self.fields_table.item(row, 1).text().strip() for row, key in enumerate(SUMMARY_FIELDS)}
        positions = [{key: self.positions_table.item(row, col).text().strip() for col, key in enumerate(POSITION_KEYS)}
                     for row in range(self.positions_table.rowCount())]
        try:
            self.ledger.confirm(self.account_id, self.selected_day, fields, positions,
                                self.pending_ids, self.complete_check.isChecked())
            self.clear_import()
            self.refresh()
            self.import_status.setText("已确认并写入 VERIFIED 快照，审计记录已保留。")
            self.statusBar().showMessage("真实账本已更新", 8000)
        except Exception as exc:
            self.error(str(exc))

    def edit_holdings(self):
        self.clear_import()
        # RC4: read holdings through ApplicationService.
        holdings_detail = self.app.portfolio.get_holdings_detail(self.account_id, self.selected_day)
        holdings, complete = holdings_detail["holdings"], holdings_detail["complete"]
        instruments = self.app.portfolio.list_instruments()
        inst_by_id = {inst.id: inst for inst in instruments}
        for iid, (holding, observed) in holdings.items():
            instrument = inst_by_id.get(iid)
            if instrument is None:
                continue
            self.add_position()
            row = self.positions_table.rowCount()-1
            values = [instrument.name, instrument.code or "", instrument.type,
                      str(holding.market_value) if holding.market_value is not None else "",
                      str(holding.quantity) if holding.quantity is not None else "", "", "", ""]
            for col, value in enumerate(values):
                self.positions_table.item(row, col).setText(value)
        self.complete_check.setChecked(complete)
        self.import_status.setText("已载入最近持仓供修改；历史金额和份额必须核对后再确认，当日收益未沿用。")
        self.go_page(1)

    def paste(self):
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData()
        if mime.hasImage():
            directory = self.db.path.parent / "clipboard"
            directory.mkdir(exist_ok=True)
            path = directory / (str(uuid4()) + ".png")
            clipboard.image().save(str(path), "PNG")
            self.import_images([str(path)])
        elif mime.hasText() and mime.text().strip().startswith("afwealth://"):
            self.link_input.setText(mime.text().strip())
            self.go_page(1)
        else:
            focused = QApplication.focusWidget()
            if hasattr(focused, "paste"):
                focused.paste()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        files = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        json_files = [p for p in files if Path(p).suffix.lower() == ".json"]
        image_files = [p for p in files if Path(p).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}]
        for path in json_files:
            self.import_portfolio_snapshot(path)
        if image_files:
            self.import_images(image_files)

    def parse_link(self):
        try:
            result = self.ledger.archive_link(self.link_input.text(), self.account_id, self.link_product.currentData())
            self.link_result.setPlainText(json.dumps(result, ensure_ascii=False, indent=2))
            self.statusBar().showMessage("链接已本地存档，未打开或执行", 6000)
        except Exception as exc:
            self.error(str(exc))

    def load_market(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入行情 CSV", "", "CSV (*.csv)")
        if path:
            try:
                count = CachedProvider(self.db, CSVProvider(path)).cache_all()
                self.statusBar().showMessage(f"已缓存 {count} 条 CSV 净值", 8000)
                self.auto_estimate()
            except Exception as exc:
                self.error(str(exc))

    def make_estimate(self):
        try:
            estimate(self.db, self.account_id, self.selected_day,
                     CachedProvider(self.db, name=self.ledger.settings()["market_provider"]))
            self.refresh()
            self.statusBar().showMessage("已生成独立 ESTIMATED 快照", 6000)
        except Exception as exc:
            self.error(str(exc))

    def save_settings(self):
        values = {k: widget.text().strip() for k, widget in self.settings_fields.items()}
        values["ai_enabled"] = str(self.ai_enabled.isChecked()).lower()
        values["ocr_enabled"] = str(self.ocr_enabled.isChecked()).lower()
        values["market_provider"] = self.provider_choice.currentText()
        values["auto_estimate"] = str(self.auto_enabled.isChecked()).lower()
        values["experience_style"] = self.home_style_choice.currentData()
        values["reduce_motion"] = str(self.reduce_motion.isChecked()).lower()
        try:
            self.ledger.save_settings(values)
            self.pages.reduce_motion = self.reduce_motion.isChecked()
            self.experience_page.change_motion(self.reduce_motion.isChecked())
            self.experience_page.change_style(self.home_style_choice.currentIndex())
            self.statusBar().showMessage("设置已保存", 6000)
        except Exception as exc:
            self.error(str(exc))

    def auto_estimate(self):
        if self.worker and self.worker.isRunning():
            return
        settings = self.ledger.settings()
        if settings.get("auto_estimate", "true") != "true":
            return
        today = date.today().isoformat()
        # RC4: read latest snapshot through ApplicationService.
        existing = self.app.portfolio.get_latest_snapshot(self.account_id, today, source="ESTIMATED")
        if existing and existing.captured_at == today and existing.source == settings["market_provider"]:
            return
        try:
            estimate(self.db, self.account_id, today, CachedProvider(self.db, name=settings["market_provider"]))
            self.refresh()
            self.statusBar().showMessage("当日行情齐备，已自动生成 ESTIMATED 估值", 8000)
        except ValueError:
            pass  # missing evidence is expected; never fabricate a complete valuation

    def generate_ai(self):
        self.refresh()
        from src.longterm.versions import RevisionStore
        from src.longterm.strategy_blueprint import TOP_LEVEL_LABELS
        active=RevisionStore(self.db).active('IPS')
        if not active or set(active['payload']['target_allocation'])==set(TOP_LEVEL_LABELS):
            from src.services.snapshot_strategy_review import review_snapshot
            result=review_snapshot(self.db,self.account_id,self.selected_day)
            self.ai_output.setPlainText(f"{result['action']} · 已执行战略分类、风险和确定性决策检查。\n"
                '缺少完整现金流或负债证据时，不生成买卖金额。复核记录可在决策记录与复盘查看。\n'+self.strategy_summary.text())
            self.action_center_page.refresh()
            return
        settings = self.ledger.settings()
        adapter = OllamaAdapter(settings["ollama_url"], settings["ollama_model"], settings["ai_enabled"] == "true")
        context = self.context
        self.busy(lambda: adapter.analyze(context), lambda text: self.ai_output.setPlainText(
            f"分析日期：{context['date']} · AI 解释，请以已核验账本为准\n\n" + text), "正在请求本机 Ollama…")

    def transaction_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("记录已发生事件")
        form = QFormLayout(dialog)
        kind = QComboBox()
        for code, label in [("DEPOSIT", "账户转入（待匹配对手账户）"), ("WITHDRAWAL", "账户转出（待匹配对手账户）"),
                            ("BUY", "买入"), ("SELL", "卖出"), ("DIVIDEND", "分红"), ("FEE", "费用")]:
            kind.addItem(label, code)
        amount = QLineEdit()
        amount.setPlaceholderText("正数金额")
        form.addRow("日期", QLabel(self.selected_day))
        form.addRow("事件", kind)
        form.addRow("金额", amount)
        form.addRow(QLabel("请仅录入已发生且已核实的事件。本操作不会下单或自动改变持仓。"))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        form.addRow(buttons)
        buttons.rejected.connect(dialog.reject)
        def save():
            try:
                self.ledger.record_transaction(self.account_id, self.selected_day, kind.currentData(), amount.text())
                dialog.accept()
                self.refresh()
            except Exception as exc:
                self.error(str(exc))
        buttons.accepted.connect(save)
        dialog.exec()

    def export_history(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出历史", "wealth-history.csv", "CSV (*.csv)")
        if path:
            try:
                with open(path, "w", encoding="utf-8-sig", newline="") as file:
                    writer = csv.writer(file)
                    writer.writerow(["date", "status", "total_asset", "daily_pnl", "cumulative_pnl", "cash"])
                    for r in self.ledger.history(self.account_id):
                        writer.writerow([r.captured_at, r.verification_status, r.total_asset, r.daily_pnl, r.cumulative_pnl, r.cash])
                self.statusBar().showMessage("历史 CSV 已导出", 5000)
            except Exception as exc:
                self.error(str(exc))

    def export_context(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出计算上下文", "wealth-context.json", "JSON (*.json)")
        if path:
            try:
                Path(path).write_text(json.dumps(self.context, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception as exc:
                self.error(str(exc))

    def backup_database(self):
        path, _ = QFileDialog.getSaveFileName(self, "备份数据库", "wealth-backup.sqlite3", "SQLite (*.sqlite3)")
        if path:
            import sqlite3
            try:
                if Path(path).resolve() == self.db.path.resolve():
                    raise ValueError("请选择不同于当前数据库的备份路径")
                with sqlite3.connect(self.db.path) as source, sqlite3.connect(path) as target:
                    source.backup(target)
                self.statusBar().showMessage("数据库已备份；原始截图请另行备份 data/imports 文件夹", 8000)
            except Exception as exc:
                self.error(str(exc))

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.statusBar().showMessage("后台任务尚未完成，请等待后关闭（最长约一分钟；首次 OCR 初始化可能更久）")
            event.ignore()
        else:
            event.accept()
