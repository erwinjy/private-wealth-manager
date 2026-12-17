"""V2.2 contextual AI drawer and correction proposal UI."""
from __future__ import annotations

from decimal import Decimal
from datetime import datetime, timezone
import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

from src.services.corrections import CorrectionService


def _money(value):
    return f"¥ {Decimal(value):,.2f}"


class CorrectionDrawer(QWidget):
    refreshRequested = Signal()

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.service = CorrectionService(owner.db)
        self.candidates = []
        self.current_candidate = None
        self.current_proposal = None
        self.setObjectName("aiDrawer")

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)
        head = QHBoxLayout()
        title = QLabel("AI 管家"); title.setObjectName("aiTitle")
        head.addWidget(title); head.addStretch()
        close = QPushButton("×"); close.setObjectName("drawerClose")
        close.clicked.connect(owner.toggle_ai_drawer); head.addWidget(close)
        root.addLayout(head)
        self.model = QLabel("当前模型：确定性本地解析 · 不自动改账")
        self.model.setObjectName("aiMeta"); root.addWidget(self.model)
        self.context = QLabel("上下文：家庭财富全景")
        self.context.setObjectName("contextBand"); self.context.setWordWrap(True)
        root.addWidget(self.context)
        self.state = QLabel("IDLE"); self.state.setObjectName("correctionState")
        root.addWidget(self.state)

        self.chat = QTextEdit(); self.chat.setReadOnly(True)
        self.chat.setObjectName("aiConversation")
        self.chat.setText("你可以让我解释资产节点，或输入：\n“昨天盒马 568 元不是我的消费，是替张三代付。”\n\n我只会先生成 Correction Proposal，确认前不会修改账本。")
        root.addWidget(self.chat, 2)

        self.candidate_label = QLabel("候选交易")
        self.candidate_label.setObjectName("drawerSection")
        self.candidate_label.hide(); root.addWidget(self.candidate_label)
        self.candidate_list = QListWidget(); self.candidate_list.setObjectName("candidateList")
        self.candidate_list.hide(); self.candidate_list.currentRowChanged.connect(self.select_candidate)
        root.addWidget(self.candidate_list, 1)

        self.recipient = QLineEdit()
        self.recipient.setPlaceholderText("应收拆分，如：张三:500, 李四:300；其余为本人消费")
        self.recipient.hide(); root.addWidget(self.recipient)

        compare = QHBoxLayout()
        self.before = QFrame(); self.before.setObjectName("beforeFact")
        before_box = QVBoxLayout(self.before)
        before_title = QLabel("修改前 · Financial Truth"); before_title.setObjectName("factLabel")
        self.before_text = QLabel("选择交易后显示"); self.before_text.setWordWrap(True)
        before_box.addWidget(before_title); before_box.addWidget(self.before_text)
        self.after = QFrame(); self.after.setObjectName("afterProposal")
        after_box = QVBoxLayout(self.after)
        after_title = QLabel("修改后 · AI 建议"); after_title.setObjectName("suggestionLabel")
        self.after_text = QLabel("尚未生成方案"); self.after_text.setWordWrap(True)
        after_box.addWidget(after_title); after_box.addWidget(self.after_text)
        compare.addWidget(self.before); compare.addWidget(self.after)
        self.before.hide(); self.after.hide(); root.addLayout(compare)

        self.impact = QLabel(); self.impact.setObjectName("impactSummary")
        self.impact.setWordWrap(True); self.impact.hide(); root.addWidget(self.impact)

        proposal_actions = QHBoxLayout()
        self.prepare_button = QPushButton("生成修改前 / 修改后")
        self.prepare_button.clicked.connect(self.prepare_proposal); self.prepare_button.hide()
        self.draft_button = QPushButton("仅保存草稿")
        self.draft_button.clicked.connect(self.save_draft); self.draft_button.hide()
        self.confirm_button = QPushButton("确认纠正")
        self.confirm_button.setObjectName("confirmCorrection")
        self.confirm_button.clicked.connect(self.confirm); self.confirm_button.hide()
        proposal_actions.addWidget(self.prepare_button)
        proposal_actions.addWidget(self.draft_button)
        proposal_actions.addWidget(self.confirm_button)
        root.addLayout(proposal_actions)

        self.feedback = QComboBox()
        self.feedback.addItem("仅纠正这一笔", "ONE_TIME")
        self.feedback.addItem("相似交易时提醒我", "REMIND_SIMILAR")
        self.feedback.addItem("建立自动规则候选（需再次审核）", "RULE_CANDIDATE")
        self.feedback.hide(); root.addWidget(self.feedback)

        compose = QHBoxLayout()
        self.prompt = QLineEdit(); self.prompt.setObjectName("aiPrompt")
        self.prompt.setPlaceholderText("描述问题或交易纠错…")
        self.prompt.returnPressed.connect(self.send)
        send = QPushButton("发送"); send.setObjectName("aiSend"); send.clicked.connect(self.send)
        compose.addWidget(self.prompt, 1); compose.addWidget(send)
        root.addLayout(compose)

    def set_context(self, *, node=None, account=None, transaction=None, asset=None):
        parts = []
        if node: parts.append("财富节点：" + str(node))
        if account: parts.append("账户：" + str(account))
        if transaction: parts.append("交易：#" + str(transaction))
        if asset: parts.append("资产：" + str(asset))
        self.context.setText("上下文：" + (" · ".join(parts) if parts else "家庭财富全景"))

    def _set_state(self, state, note=None):
        self.state.setText(state)
        if note:
            self.chat.append("\n" + note)

    @staticmethod
    def _extract_amount(text):
        matches = re.findall(r"(?:¥|￥)?\s*(\d+(?:\.\d{1,2})?)\s*元?", text)
        return Decimal(matches[0]) if matches else None

    @staticmethod
    def _extract_person(text):
        match = re.search(r"(?:替|帮)([\u4e00-\u9fffA-Za-z]{1,8}?)(?:代付|垫付|买|支付)", text)
        return match.group(1) if match else ""

    def send(self):
        text = self.prompt.text().strip()
        if not text:
            return
        self.chat.append("\n你：" + text)
        self.prompt.clear()
        amount = self._extract_amount(text)
        if any(word in text for word in ("代付", "垫付", "不是我的消费", "拆分")) and amount:
            self._set_state("SEARCHING_TRANSACTION", "AI 建议：正在查找候选交易；此时账本未修改。")
            self.candidates = self.service.search_transactions("personal", amount=amount)
            self.candidate_list.clear()
            for row in self.candidates:
                source = "/".join(row["sources"]) or "本地账本"
                self.candidate_list.addItem(
                    f"{row['occurred_at'][:10]} · {row['account']}\n"
                    f"{row['merchant']}  {_money(row['amount'])} · {row['category']} · {source}")
            self.candidate_label.show(); self.candidate_list.show()
            self.recipient.show(); self.prepare_button.show()
            person = self._extract_person(text)
            if person:
                self.recipient.setText(f"{person}:{amount}")
            if len(self.candidates) == 1:
                self.candidate_list.setCurrentRow(0)
                self._set_state("USER_EDITING", "找到 1 笔候选。请核对对象与拆分，再生成方案。")
            elif len(self.candidates) > 1:
                self._set_state("MULTIPLE_CANDIDATES",
                    f"我找到 {len(self.candidates)} 笔可能对应的交易，请选择；不会自动猜测。")
            else:
                self._set_state("REVIEW_REQUIRED", "没有找到可靠候选，未生成纠错方案。")
            return
        self._set_state("REVIEW_REQUIRED",
            "当前本地版本可检索并生成交易纠错方案。没有明确交易金额时，我不会猜测或改账。")

    def select_candidate(self, index):
        if not 0 <= index < len(self.candidates):
            return
        self.current_candidate = self.candidates[index]
        row = self.current_candidate
        self.before_text.setText(
            f"个人消费\n{_money(row['amount'])}\n\n"
            f"分类：{row['category']}\n账户：{row['account']}\n数据状态：Financial Truth")
        self.before.show(); self.after.show()
        self.after_text.setText("填写应收对象与金额后生成方案。\n确认前不会修改任何账务记录。")
        self.set_context(transaction=row["id"], account=row["account"])
        self._set_state("USER_EDITING")

    def _allocations(self):
        if not self.current_candidate:
            raise ValueError("请先选择候选交易")
        text = self.recipient.text().strip().replace("，", ",").replace("：", ":")
        if not text:
            raise ValueError("请填写应收对象与金额")
        allocations = []
        receivable = Decimal(0)
        for part in text.split(","):
            if not part.strip():
                continue
            name, separator, raw = part.partition(":")
            if not separator or not name.strip():
                raise ValueError("拆分格式应为 姓名:金额")
            value = Decimal(raw.strip())
            allocations.append({"component_type": "RECEIVABLE",
                                "person_name": name.strip(), "amount": str(value)})
            receivable += value
        total = Decimal(self.current_candidate["amount"])
        if receivable > total:
            raise ValueError("应收拆分总额不能超过原交易")
        if receivable < total:
            allocations.insert(0, {"component_type": "EXPENSE", "amount": str(total-receivable)})
        return allocations

    def prepare_proposal(self):
        try:
            self._set_state("VALIDATING")
            governed_at = datetime.now(timezone.utc).isoformat()
            self.current_proposal = self.service.propose_reclassification(
                self.current_candidate["id"], self._allocations(),
                payer_account_id=self.current_candidate.get("account_id"),
                recorded_at=governed_at)
            proposal = self.current_proposal
            lines = []
            for row in proposal["payload"]["allocations"]:
                label = "我的消费" if row["component_type"] == "EXPENSE" else "应收" + row["person_name"]
                lines.append(f"{label}  {_money(row['amount'])}")
            self.after_text.setText("代付 / 拆分\n" + "\n".join(lines) +
                f"\n\nAI 建议 · 模型 {proposal['model']}\n证据：已入账原交易")
            impact = proposal["impact"]
            self.impact.setText(
                "影响预览（尚未执行）\n"
                f"净资产：{_money(impact['net_worth'])}    "
                f"家庭收入：{_money(impact['income'])}\n"
                f"家庭消费：{_money(impact['consumption'])}    "
                f"应收账款：+{_money(impact['receivables'])}")
            self.impact.show(); self.draft_button.show(); self.confirm_button.show(); self.feedback.show()
            self._set_state("READY_TO_CONFIRM", "方案已通过借贷平衡校验。请二次确认。")
        except Exception as exc:
            self._set_state("FAILED", "纠错方案未通过校验，未执行任何修改：" + str(exc))

    def save_draft(self):
        if not self.current_proposal:
            return
        try:
            self.service.save_draft(
                self.current_proposal["id"],
                recorded_at=datetime.now(timezone.utc).isoformat())
            self._set_state("DRAFT", "方案已保存为草稿，账本未修改。")
            self.confirm_button.setEnabled(False)
        except Exception as exc:
            self._set_state("FAILED", str(exc))

    def confirm(self):
        if not self.current_proposal:
            return
        answer = QMessageBox.question(self, "确认纠正",
            "这将创建新的平衡纠错分录并保留原始交易。是否确认？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            self._set_state("USER_EDITING", "已取消确认，账本未修改。")
            return
        try:
            self._set_state("APPLYING")
            governed_at = datetime.now(timezone.utc).isoformat()
            result = self.service.confirm(self.current_proposal["id"], confirmed=True,
                feedback_mode=self.feedback.currentData(), recorded_at=governed_at)
            self._set_state(result["state"],
                "纠错已完成。原始记录、Correction Proposal、平衡分录和 Audit Log 均已保留。")
            self.confirm_button.setEnabled(False)
            self.refreshRequested.emit()
        except Exception as exc:
            self._set_state("FAILED", "账务校验失败，未执行任何修改：" + str(exc))

    def open_for_transaction(self, transaction_id):
        rows = self.service.search_transactions("personal", transaction_id=transaction_id)
        if rows:
            self.candidates = rows
            self.candidate_list.clear()
            row = rows[0]
            self.candidate_list.addItem(f"{row['occurred_at'][:10]} · {row['merchant']} · {_money(row['amount'])}")
            self.candidate_label.show(); self.candidate_list.show(); self.recipient.show(); self.prepare_button.show()
            self.candidate_list.setCurrentRow(0)
