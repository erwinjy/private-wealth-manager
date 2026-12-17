"""Read frozen backend decisions and append user feedback without placing orders."""
import json
from datetime import datetime, timezone
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QLabel, QListWidget,
    QPlainTextEdit, QPushButton, QLineEdit, QMessageBox,QCheckBox)
from src.reviews.decision_log import DecisionLog
from src.services.instrument_identity import InstrumentIdentityService
from src.models.entities import TruthSuspense,DataSourceState
from sqlalchemy import select,func


class ActionCenterPage(QWidget):
    def __init__(self, owner):
        super().__init__(); self.owner=owner; self.log=DecisionLog(owner.db); self.records=[]
        layout=QVBoxLayout(self)
        title=QLabel('决策记录与复盘'); title.setObjectName('sectionTitle'); layout.addWidget(title)
        note=QLabel('DEVELOPMENT · 显示后端已冻结的 Proposal。反馈仅用于复盘，不执行交易。\n'
                    '自动生成决策的完整数据链路尚未接通；没有记录时不会填入演示建议。')
        note.setWordWrap(True); layout.addWidget(note)
        self.needs=QLabel();self.needs.setWordWrap(True);layout.addWidget(self.needs)
        self.status=QLabel(); layout.addWidget(self.status)
        self.items=QListWidget(); self.items.setMaximumHeight(180); layout.addWidget(self.items)
        self.details=QPlainTextEdit(); self.details.setReadOnly(True); layout.addWidget(self.details)
        self.reason=QLineEdit(); self.reason.setPlaceholderText('记录你的复核意见（请勿填写密码或令牌）'); layout.addWidget(self.reason)
        self.accept_proposal=QCheckBox('我已核验并确认此 Proposal（仅记录确认，不执行交易）');layout.addWidget(self.accept_proposal)
        self.save=QPushButton('保存复核意见'); self.save.clicked.connect(self.record_feedback); layout.addWidget(self.save)
        refresh=QPushButton('刷新记录'); refresh.clicked.connect(self.refresh); layout.addWidget(refresh)
        self.items.currentRowChanged.connect(self.show_record); self.refresh()

    def refresh(self):
        self.records=self.log.list_records(); self.items.clear()
        due=self.log.due(datetime.now(timezone.utc).isoformat())
        now=datetime.now(timezone.utc).isoformat()
        pending_products=len(InstrumentIdentityService(self.log.db).pending(now))
        # RC4: read pending counts through ApplicationService.
        counts = self.owner.app.wealth.get_pending_counts() if hasattr(self.owner, "app") else {"suspense": 0, "disconnected": 0}
        suspense = counts["suspense"]
        disconnected = counts["disconnected"]
        self.needs.setText(f'需要处理：待核验产品 {pending_products} · 对账差额 {suspense} · 未连接数据源 {disconnected}')
        self.status.setText(f'已冻结决策 {len(self.records)} 条 · 到期未复盘 {len(due)} 项')
        self.items.addItems([f'#{r["id"]} · {r["as_of"]} · {r["proposal"]["action"]}' for r in self.records])
        self.save.setEnabled(bool(self.records))
        if self.records:self.items.setCurrentRow(0)
        else:self.details.setPlainText('尚无真实决策记录。请先完成 IPS 和账户、市场证据校验。')

    def show_record(self, index):
        self.accept_proposal.setChecked(False)
        if 0<=index<len(self.records):
            self.details.setPlainText(json.dumps(self.records[index],ensure_ascii=False,indent=2))

    def record_feedback(self):
        index=self.items.currentRow()
        if not 0<=index<len(self.records):return
        try:
            self.log.record_feedback(self.records[index]['id'],self.reason.text(),accepted=self.accept_proposal.isChecked())
            self.reason.clear(); self.status.setText('复核意见已存入决策日志；未执行任何交易。')
        except ValueError as exc:QMessageBox.warning(self,'意见未保存',str(exc))
