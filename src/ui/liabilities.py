from PySide6.QtCore import QDate
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel, QPushButton,
    QComboBox, QLineEdit, QDialog, QDialogButtonBox, QMessageBox, QTableWidget, QTableWidgetItem,
    QHeaderView, QAbstractItemView, QDateEdit)
from src.services.liabilities import LiabilityService, LIABILITY_TYPES
from src.ui.accounts import CURRENCIES
from src.ui.widgets import MetricCard, money


class LiabilityDialog(QDialog):
    def __init__(self, service, parent=None):
        super().__init__(parent); self.service=service; self.saved_id=None
        self.setWindowTitle("添加负债"); self.setMinimumWidth(500)
        layout=QVBoxLayout(self); title=QLabel("这笔负债来自哪里？"); title.setObjectName("sectionTitle"); layout.addWidget(title)
        tip=QLabel("负债余额使用正数记录。信用卡额度和贷款年利率均为选填。")
        tip.setObjectName("subtitle"); layout.addWidget(tip)
        form=QFormLayout(); form.setSpacing(14)
        self.platform=QLineEdit(); self.platform.setPlaceholderText("例如：招商银行、住房公积金中心")
        self.name=QLineEdit(); self.name.setPlaceholderText("例如：日常信用卡、住房贷款")
        self.type=QComboBox(); self.type.addItems(LIABILITY_TYPES)
        self.currency=QComboBox(); self.currency.addItems(CURRENCIES)
        self.limit=QLineEdit(); self.limit.setPlaceholderText("信用卡额度，选填")
        self.rate=QLineEdit(); self.rate.setPlaceholderText("年利率百分数，选填")
        self.due=QLineEdit(); self.due.setPlaceholderText("每月还款日 1–31，选填")
        self.statement=QLineEdit(); self.statement.setPlaceholderText("每月账单日 1–31，选填")
        self.note=QLineEdit(); self.note.setPlaceholderText("选填")
        for label,field in [("银行 / 机构",self.platform),("负债名称",self.name),("负债类型",self.type),("币种",self.currency),
                            ("信用额度",self.limit),("年利率 %",self.rate),("账单日",self.statement),("还款日",self.due),("备注",self.note)]: form.addRow(label,field)
        layout.addLayout(form)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("添加负债"); buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.save); buttons.rejected.connect(self.reject); layout.addWidget(buttons)

    def save(self):
        try:
            self.saved_id=self.service.add(self.platform.text(),self.name.text(),self.type.currentText(),self.currency.currentText(),
                self.limit.text(),self.rate.text(),self.due.text(),self.note.text(),self.statement.text()); self.accept()
        except ValueError as exc: QMessageBox.warning(self,"请检查信息",str(exc))


class LiabilityAmountDialog(QDialog):
    def __init__(self, title, button, day, repayment=False, parent=None, accounts=None):
        super().__init__(parent); self.setWindowTitle(title); self.setMinimumWidth(420)
        layout=QVBoxLayout(self); heading=QLabel(title); heading.setObjectName("sectionTitle"); layout.addWidget(heading)
        form=QFormLayout(); self.day=QDateEdit(QDate.fromString(day,"yyyy-MM-dd")); self.day.setCalendarPopup(True); self.day.setMaximumDate(QDate.currentDate())
        self.amount=QLineEdit(); self.amount.setPlaceholderText("请输入正数")
        form.addRow("日期",self.day); form.addRow("还款金额" if repayment else "当前未还余额",self.amount)
        self.minimum=None
        self.account=None
        if repayment:
            self.account=QComboBox()
            for row in accounts or []:
                self.account.addItem(f"{row.name} · {row.platform} ({row.currency})", row.id)
            form.addRow("付款账户", self.account)
        if not repayment:
            self.minimum=QLineEdit(); self.minimum.setPlaceholderText("信用卡最低还款额，选填"); form.addRow("最低还款额",self.minimum)
        layout.addLayout(form); buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(button); buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addWidget(buttons)


class LiabilitiesPage(QWidget):
    def __init__(self, owner):
        super().__init__(); self.owner=owner; self.service=LiabilityService(owner.db); self.rows=[]
        layout=QVBoxLayout(self); layout.setContentsMargins(0,0,0,0); layout.setSpacing(18)
        header=QHBoxLayout(); copy=QVBoxLayout(); title=QLabel("负债不是负数资产，而是一套独立账本。"); title.setObjectName("sectionTitle")
        copy.addWidget(title); copy.addWidget(QLabel("记录信用卡与贷款余额，净资产会自动扣除同币种负债。")); header.addLayout(copy); header.addStretch()
        add=QPushButton("＋ 添加负债"); add.setObjectName("primary"); add.clicked.connect(self.add_liability); header.addWidget(add); layout.addLayout(header)
        filters=QHBoxLayout(); self.currency=QComboBox(); self.currency.addItems(CURRENCIES); self.type=QComboBox(); self.type.addItems(["全部负债"]+LIABILITY_TYPES)
        filters.addWidget(QLabel("币种")); filters.addWidget(self.currency); filters.addWidget(QLabel("类型")); filters.addWidget(self.type); filters.addStretch(); layout.addLayout(filters)
        cards=QHBoxLayout(); self.total=MetricCard("当前总负债",True); self.cards=MetricCard("信用卡未还"); self.loans=MetricCard("贷款及其他")
        for card in (self.total,self.cards,self.loans): cards.addWidget(card)
        layout.addLayout(cards)
        self.table=QTableWidget(0,9); self.table.setHorizontalHeaderLabels(["银行 / 机构","负债名称","类型","未还余额","最近日期","额度 / 利率","账单 / 还款","最低还款","操作"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); self.table.verticalHeader().setVisible(False); self.table.setAlternatingRowColors(True); layout.addWidget(self.table)
        self.note=QLabel(); self.note.setObjectName("subtitle"); self.note.setWordWrap(True); layout.addWidget(self.note); layout.addStretch()
        self.currency.currentTextChanged.connect(self.refresh); self.type.currentTextChanged.connect(self.refresh)

    def refresh(self, *args):
        result=self.service.overview(self.owner.selected_day,self.currency.currentText(),self.type.currentText()); self.rows=result["rows"]
        self.total.update_value(result["total"],f"{result['known']} / {result['accounts']} 笔有余额")
        self.cards.update_value(result["cards"],"信用卡当前未还"); self.loans.update_value(result["loans"],"贷款与其他负债")
        self.table.setRowCount(len(self.rows))
        for i,row in enumerate(self.rows):
            terms=money(row["limit"]) if row["type"]=="信用卡" else ((str(row["rate"])+"%") if row["rate"] is not None else "—")
            cycle=(f'{row["statement_day"] or "—"} / {row["due_day"] or "—"}')
            for j,value in enumerate([row["platform"],row["name"],row["type"],money(row["balance"]),row["date"] or "尚未记录",terms,cycle,money(row["minimum"])]):
                self.table.setItem(i,j,QTableWidgetItem(str(value)))
            actions=QWidget(); buttons=QHBoxLayout(actions); buttons.setContentsMargins(2,2,2,2)
            balance=QPushButton("记余额"); balance.setObjectName("compactAction"); balance.clicked.connect(lambda _,lid=row["id"]:self.record_balance(lid))
            repay=QPushButton("记还款"); repay.setObjectName("compactAction"); repay.clicked.connect(lambda _,lid=row["id"]:self.repay(lid))
            buttons.addWidget(balance); buttons.addWidget(repay); self.table.setCellWidget(i,8,actions); self.table.setRowHeight(i,48)
        self.note.setText(f"{result['stale']} 笔使用历史余额。未知余额不会当作零；不同币种分别汇总。记还款会创建还款记录和新的余额证据。")

    def add_liability(self):
        dialog=LiabilityDialog(self.service,self)
        if dialog.exec(): self.refresh(); self.owner.refresh()

    def record_balance(self, liability_id):
        dialog=LiabilityAmountDialog("记录当前余额","保存余额",self.owner.selected_day,parent=self)
        if dialog.exec():
            try: self.service.record_balance(liability_id,dialog.day.date().toString("yyyy-MM-dd"),dialog.amount.text(),dialog.minimum.text()); self.refresh(); self.owner.refresh()
            except ValueError as exc: QMessageBox.warning(self,"无法保存",str(exc))

    def repay(self, liability_id):
        accounts=self.owner.ledger.accounts()
        dialog=LiabilityAmountDialog("登记还款","确认还款",self.owner.selected_day,True,self,accounts)
        if dialog.exec():
            try:
                if not dialog.account or dialog.account.currentData() is None:
                    raise ValueError("请选择付款账户")
                self.service.repay_from_account(liability_id,dialog.day.date().toString("yyyy-MM-dd"),
                    dialog.amount.text(),int(dialog.account.currentData()))
                self.refresh(); self.owner.refresh()
            except ValueError as exc: QMessageBox.warning(self,"无法保存",str(exc))
