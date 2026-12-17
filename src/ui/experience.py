"""Six selectable wealth experiences backed by the same local ledger."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QPropertyAnimation, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSlider,
    QStackedWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
    QMenu,
)

from src.services.asset_categories import asset_overview
from src.services.institutions import institution_overview
from src.services.liabilities import LiabilityService
from src.ui.widgets import money
from src.services.experience_facts import flow_links, known_net, cash_scenario


STYLE_OPTIONS = [("N", "家庭财富全景")]


def amount(value: Decimal | None, prefix="¥") -> str:
    return "尚无数据" if value is None else f"{prefix} {money(value)}"


def action(text, callback, primary=False):
    widget = QPushButton(text)
    widget.setProperty("role", "primary" if primary else "quiet")
    widget.clicked.connect(callback)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


class AnimatedStack(QStackedWidget):
    """Short opacity transition that can be disabled for reduced motion."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.reduce_motion = False
        self._animation = None

    def setCurrentIndex(self, index):  # noqa: N802 - Qt API spelling
        if index == self.currentIndex():
            return
        super().setCurrentIndex(index)
        widget = self.currentWidget()
        if self.reduce_motion or widget is None or not self.isVisible():
            return
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", self)
        animation.setDuration(280)
        animation.setStartValue(0.08)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.finished.connect(lambda w=widget: w.setGraphicsEffect(None))
        self._animation = animation
        animation.start()


class CanvasBase(QWidget):
    def __init__(self, owner, object_name):
        super().__init__()
        self.owner = owner
        self.setObjectName(object_name)

    def open_page(self, index):
        self.owner.go_page(index)

    def open_assets(self, dimension):
        self.owner.institutions_page.enter_view(dimension)
        self.owner.go_page(6)


class FlowCanvas(QWidget):
    def __init__(self):
        super().__init__()
        self.data = {}
        self.setMinimumHeight(490)

    def set_data(self, data):
        self.data = data
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(24, 20, -24, -20)
        p.fillRect(self.rect(), QColor("#f7f2e9"))
        p.setFont(QFont("Microsoft YaHei UI", 10))
        platforms = self.data.get("platforms") or [("等待添加账户", None)]
        categories = self.data.get("categories") or [("等待资产分类", None)]
        platforms = platforms[:4]
        categories = categories[:5]
        left_x, right_x = rect.left() + 22, rect.right() - 220
        node_w = 198
        top = rect.top() + 74
        gap_left = max(74, (rect.height() - 130) / max(len(platforms), 1))
        gap_right = max(62, (rect.height() - 120) / max(len(categories), 1))
        p.setPen(QColor("#6c675f"))
        p.drawText(QRectF(left_x, rect.top(), node_w, 35), "资金来源平台")
        p.drawText(QRectF(right_x, rect.top(), node_w, 35), "资产类型")
        colors = ["#315f6d", "#768f75", "#c39a62", "#816f91", "#ab6655"]
        left_points, right_points = [], []
        for i, (name, value) in enumerate(platforms):
            y = top + i * gap_left
            left_points.append(QPointF(left_x + node_w, y + 25))
            p.setBrush(QColor("#fffdf8")); p.setPen(QPen(QColor("#ded5c8"), 1))
            p.drawRoundedRect(QRectF(left_x, y, node_w, 50), 15, 15)
            p.setPen(QColor("#25231f")); p.drawText(QRectF(left_x + 15, y + 8, node_w - 30, 20), name)
            p.setPen(QColor("#847d72")); p.drawText(QRectF(left_x + 15, y + 27, node_w - 30, 18), amount(value))
        for i, (name, value) in enumerate(categories):
            y = top + i * gap_right
            right_points.append(QPointF(right_x, y + 22))
            p.setBrush(QColor(colors[i % len(colors)])); p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(right_x, y, node_w, 45), 14, 14)
            p.setPen(QColor("#ffffff")); p.drawText(QRectF(right_x + 14, y + 7, node_w - 28, 18), name)
            p.drawText(QRectF(right_x + 14, y + 24, node_w - 28, 16), amount(value))
        for platform, category, value in self.data.get("links", []):
            pi = next((i for i, row in enumerate(platforms) if row[0] == platform), None)
            ci = next((i for i, row in enumerate(categories) if row[0] == category), None)
            if pi is None or ci is None:
                continue
            start, end = left_points[pi], right_points[ci]
            path = QPainterPath(start)
            span = end.x() - start.x()
            path.cubicTo(start.x()+span*.42, start.y(), end.x()-span*.42, end.y(), end.x(), end.y())
            color = QColor(colors[ci % len(colors)]); color.setAlpha(105)
            p.setPen(QPen(color, 10, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPath(path)
        total = self.data.get("total")
        debt = self.data.get("debt")
        net = self.data.get("net")
        center = QRectF(rect.center().x() - 112, rect.bottom() - 90, 224, 66)
        p.setBrush(QColor("#222a28")); p.setPen(Qt.PenStyle.NoPen); p.drawRoundedRect(center, 19, 19)
        p.setPen(QColor("#ffffff")); p.setFont(QFont("Microsoft YaHei UI", 10))
        p.drawText(center.adjusted(16, 7, -16, -30), "净资产")
        p.setFont(QFont("Microsoft YaHei UI", 17, QFont.Weight.Bold))
        p.drawText(center.adjusted(16, 26, -16, -7), amount(net))
        if debt:
            p.setPen(QPen(QColor("#dc6a55"), 8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(rect.center().x() - 180, rect.bottom() - 57), QPointF(center.left() - 12, rect.bottom() - 57))
            p.setPen(QColor("#a95140")); p.setFont(QFont("Microsoft YaHei UI", 9))
            p.drawText(QRectF(rect.center().x() - 300, rect.bottom() - 82, 120, 22), "负债 " + amount(debt))


class FlowExperience(CanvasBase):
    def __init__(self, owner):
        super().__init__(owner, "experienceJ")
        layout = QVBoxLayout(self); layout.setContentsMargins(28, 20, 28, 24); layout.setSpacing(12)
        row = QHBoxLayout(); title = QLabel("资产地图"); title.setObjectName("heroTitle")
        self.net = QLabel(); self.net.setObjectName("heroValue")
        row.addWidget(title); row.addStretch(); row.addWidget(self.net); layout.addLayout(row)
        self.canvas = FlowCanvas(); layout.addWidget(self.canvas, 1)
        buttons = QHBoxLayout(); buttons.addWidget(action("按平台查看", lambda: self.open_assets(0), True)); buttons.addWidget(action("按资产类型查看", lambda: self.open_assets(1))); buttons.addWidget(action("查看负债", lambda: self.open_page(7))); buttons.addStretch(); layout.addLayout(buttons)

    def refresh(self, data):
        total, debt = data["institutions"]["total"], data["liabilities"]["total"]
        self.net.setText("净资产  " + amount(known_net(data)))
        self.canvas.set_data({"platforms": [(g["platform"], g["balance"]) for g in data["institutions"]["groups"]], "categories": [(g["category"], g["value"]) for g in data["assets"]["groups"]], "total": total, "debt": debt, "net": known_net(data), "links": flow_links(data["assets"]["rows"])})


class TimelineCanvas(QWidget):
    def __init__(self):
        super().__init__(); self.rows = []; self.setMinimumHeight(420)

    def set_rows(self, rows):
        self.rows = rows[-8:]; self.update()

    def paintEvent(self, event):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing); p.fillRect(self.rect(), QColor("#17191d"))
        r = self.rect().adjusted(35, 30, -35, -35); y = r.center().y()
        p.setPen(QPen(QColor("#525862"), 2)); p.drawLine(r.left(), y, r.right(), y)
        rows = self.rows or [("今天", None, "等待第一份资产记录")]
        step = r.width() / max(len(rows), 1)
        for i, row in enumerate(rows):
            x = r.left() + step * (i + .5); date, value, status = row
            p.setBrush(QColor("#d3b675") if i == len(rows)-1 else QColor("#727985")); p.setPen(Qt.PenStyle.NoPen); p.drawEllipse(QPointF(x, y), 7, 7)
            p.setPen(QColor("#eef0f2")); p.setFont(QFont("Microsoft YaHei UI", 9)); p.drawText(QRectF(x-70, y+18, 140, 23), Qt.AlignmentFlag.AlignCenter, date)
            direction = -1 if i % 2 == 0 else 1
            box_y = y - 125 if direction < 0 else y + 60
            box = QRectF(x - 77, box_y, 154, 70)
            p.setBrush(QColor("#24272d")); p.setPen(QPen(QColor("#393e46"), 1)); p.drawRoundedRect(box, 13, 13)
            p.setPen(QColor("#d9dde2")); p.drawText(box.adjusted(12, 9, -12, -38), status)
            p.setPen(QColor("#d3b675")); p.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold)); p.drawText(box.adjusted(12, 34, -12, -8), amount(value))


class TimelineExperience(CanvasBase):
    def __init__(self, owner):
        super().__init__(owner, "experienceK")
        layout = QVBoxLayout(self); layout.setContentsMargins(28, 22, 28, 24)
        title = QLabel("财富时间轴"); title.setObjectName("heroTitle"); layout.addWidget(title)
        sub = QLabel("每一次上传、收益与偿还，构成可回看的财富轨迹"); sub.setObjectName("sub"); layout.addWidget(sub)
        self.canvas = TimelineCanvas(); layout.addWidget(self.canvas, 1)
        row = QHBoxLayout(); row.addWidget(action("上传今天的截图", owner.phone_transfer, True)); row.addWidget(action("进入完整资产轨迹", lambda: self.open_page(3))); row.addStretch(); layout.addLayout(row)

    def refresh(self, data):
        rows = [(r.captured_at, r.total_asset, "资产核验" if r.verification_status == "VERIFIED" else "行情估值") for r in data["history"] if r.captured_at <= self.owner.selected_day]
        self.canvas.set_rows(rows)


class VaultExperience(CanvasBase):
    def __init__(self, owner):
        super().__init__(owner, "experienceL")
        layout = QHBoxLayout(self); layout.setContentsMargins(24, 22, 24, 24); layout.setSpacing(14)
        section = QFrame(); section.setObjectName("vaultNav"); left = QVBoxLayout(section)
        brand = QLabel("私人金库"); brand.setObjectName("heroTitle"); left.addWidget(brand)
        for label, index in [("资产", 6), ("负债", 7), ("凭证", 1), ("报告", 4)]: left.addWidget(action(label, lambda checked=False, i=index: self.open_page(i)))
        left.addStretch(); left.addWidget(QLabel("本地存储 · 可追溯")); layout.addWidget(section, 1)
        accounts = QFrame(); accounts.setObjectName("vaultList"); middle = QVBoxLayout(accounts); middle.addWidget(QLabel("机构与账户")); self.list = QListWidget(); middle.addWidget(self.list); middle.addWidget(action("＋ 添加账户", owner.new_account)); layout.addWidget(accounts, 2)
        detail = QFrame(); detail.setObjectName("vaultDetail"); right = QVBoxLayout(detail)
        self.detail_title = QLabel("选择一个账户"); self.detail_title.setObjectName("detailTitle"); right.addWidget(self.detail_title)
        self.detail_amount = QLabel("—"); self.detail_amount.setObjectName("heroValue"); right.addWidget(self.detail_amount)
        right.addSpacing(15); right.addWidget(QLabel("最近凭证与核验")); self.audit = QLabel(); self.audit.setWordWrap(True); right.addWidget(self.audit)
        right.addStretch(); right.addWidget(action("导入新截图", lambda: self.open_selected(1), True)); right.addWidget(action("打开账户账本", lambda: self.open_selected(0))); layout.addWidget(detail, 4)
        self.list.currentRowChanged.connect(self.select_row); self.rows = []

    def open_selected(self, page):
        row = self.list.currentRow()
        if 0 <= row < len(self.rows):
            self.owner.account.setCurrentIndex(self.owner.account.findData(self.rows[row]["id"]))
            self.open_page(page)

    def select_row(self, row):
        if 0 <= row < len(self.rows):
            item = self.rows[row]; self.detail_title.setText(item["platform"] + " · " + item["name"]); self.detail_amount.setText(amount(item["balance"])); self.audit.setText(f"最近核验：{item['date'] or '尚未建档'}\n账户用途：{item['account_type']}\n状态：{'需要更新' if item['stale'] else '资料有效'}")

    def refresh(self, data):
        current = self.list.currentRow(); self.rows = data["institutions"]["rows"]; self.list.clear()
        for row in self.rows: self.list.addItem(f"{row['platform']}\n{row['name']}")
        if self.rows: self.list.setCurrentRow(max(0, min(current, len(self.rows)-1)))


class CopilotExperience(CanvasBase):
    def __init__(self, owner):
        super().__init__(owner, "experienceM")
        layout = QVBoxLayout(self); layout.setContentsMargins(50, 30, 50, 28); layout.setSpacing(16)
        title = QLabel("今天想了解什么？"); title.setObjectName("heroTitle"); title.setAlignment(Qt.AlignmentFlag.AlignCenter); layout.addWidget(title)
        chips = QHBoxLayout()
        for text in ("为什么净资产变化？", "先还房贷还是定投？", "检查现金是否充足"):
            chips.addWidget(action(text, lambda checked=False, q=text: self.ask(q)))
        layout.addLayout(chips)
        answer = QFrame(); answer.setObjectName("answer"); box = QVBoxLayout(answer)
        self.answer_title = QLabel("财富档案摘要"); self.answer_title.setObjectName("detailTitle"); box.addWidget(self.answer_title)
        self.answer = QLabel(); self.answer.setWordWrap(True); self.answer.setMinimumHeight(190); box.addWidget(self.answer)
        self.sources = QLabel(); self.sources.setObjectName("sub"); self.sources.setWordWrap(True); box.addWidget(self.sources); layout.addWidget(answer, 1)
        actions = QHBoxLayout(); actions.addWidget(action("上传截图", owner.phone_transfer)); actions.addWidget(action("添加账户", owner.new_account)); actions.addWidget(action("创建完整分析", lambda: self.open_page(4), True)); actions.addStretch(); layout.addLayout(actions)
        compose = QHBoxLayout(); self.prompt = QLineEdit(); self.prompt.setPlaceholderText("随时提问，输入问题后按回车"); self.prompt.returnPressed.connect(lambda: self.ask(self.prompt.text())); compose.addWidget(self.prompt, 1); compose.addWidget(action("发送 →", lambda: self.ask(self.prompt.text()), True)); layout.addLayout(compose); self.data = None

    def ask(self, question):
        if not question.strip() or not self.data: return
        self.answer_title.setText(question)
        total, debt = self.data["institutions"]["total"], self.data["liabilities"]["total"]
        net = known_net(self.data)
        largest = max(self.data["assets"]["groups"], key=lambda x: x["value"] or 0, default=None)
        self.answer.setText(f"当前已记录资产为 {amount(total)}，负债为 {amount(debt)}，净资产为 {amount(net)}。" + (f"已知持仓中占比最高的是{largest['category']}（{amount(largest['value'])}）。" if largest else "目前缺少完整持仓分类，建议先上传最近截图。") + "\n\nDISCONNECTED：当前为固定账本摘要，并非通用 AI 问答。未完成 IPS 和证据校验前不产生投资建议。")
        self.sources.setText(f"依据：{self.data['institutions']['known']} 个有余额记录的账户 · {self.data['liabilities']['known']} 笔有余额记录的负债 · 截至 {self.owner.selected_day}")
        self.prompt.clear()

    def refresh(self, data):
        self.data = data; self.ask("财富档案摘要")


class FamilyCanvas(QWidget):
    nodeClicked = Signal(dict)
    nodeContextRequested = Signal(dict, object)

    def __init__(self):
        super().__init__()
        self.data = {}
        self.node_rects = []
        self.hovered_key = None
        self.setMinimumHeight(560)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.landscape = QPixmap(str(Path(__file__).resolve().parent / "assets" / "family-wealth-map-v2.png"))

    def set_data(self, data):
        self.data = data or {}
        self.update()

    def _draw_landscape(self, p, r):
        if not self.landscape.isNull():
            scaled = self.landscape.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                            Qt.TransformationMode.SmoothTransformation)
            source_x = max(0, (scaled.width() - self.width()) // 2)
            source_y = max(0, (scaled.height() - self.height()) // 2)
            p.drawPixmap(self.rect(), scaled, scaled.rect().adjusted(
                source_x, source_y, source_x - max(0, scaled.width()-self.width()),
                source_y - max(0, scaled.height()-self.height())))
            return
        # Warm neutral panorama with three clearly separated financial territories.
        p.fillRect(self.rect(), QColor("#f7f1e7"))
        # distant mountains
        p.setPen(Qt.PenStyle.NoPen)
        for color, y, amp in [("#ece5d8", .33, .10), ("#e6decf", .42, .08)]:
            path = QPainterPath(QPointF(r.left(), r.top()+r.height()*y))
            step = r.width()/8
            for i in range(9):
                x = r.left()+i*step
                yy = r.top()+r.height()*y + (amp*r.height() if i%2 else -amp*r.height())
                path.lineTo(x, yy)
            path.lineTo(r.right(), r.bottom()); path.lineTo(r.left(), r.bottom()); path.closeSubpath()
            p.setBrush(QColor(color)); p.drawPath(path)
        # territory washes
        territories = [
            (QRectF(r.left(), r.top()+r.height()*.22, r.width()*.31, r.height()*.67), "#dfe7d8"),
            (QRectF(r.left()+r.width()*.25, r.top()+r.height()*.20, r.width()*.47, r.height()*.69), "#eadfce"),
            (QRectF(r.left()+r.width()*.66, r.top()+r.height()*.19, r.width()*.34, r.height()*.72), "#d9e5eb"),
        ]
        for rect, color in territories:
            p.setBrush(QColor(color)); p.drawEllipse(rect)
        # river / paths
        river = QPainterPath(QPointF(r.left()+r.width()*.02, r.top()+r.height()*.76))
        river.cubicTo(r.left()+r.width()*.22, r.top()+r.height()*.68, r.left()+r.width()*.28, r.top()+r.height()*.95, r.left()+r.width()*.46, r.top()+r.height()*.78)
        river.cubicTo(r.left()+r.width()*.59, r.top()+r.height()*.66, r.left()+r.width()*.68, r.top()+r.height()*.88, r.left()+r.width()*.82, r.top()+r.height()*.78)
        p.setPen(QPen(QColor("#b8d3d2"), 18, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)); p.drawPath(river)
        p.setPen(QPen(QColor("#eef5ef"), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)); p.drawPath(river)

    def _node_value(self, key):
        row = next((item for item in self.data.get("nodes", []) if item.get("node_id") == key), None)
        value = row.get("amount") if row else None
        return "未配置" if value is None else amount(value)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.rect().adjusted(10, 6, -10, -6)
        self._draw_landscape(p, r)
        self.node_rects = []

        # Territory titles are intentionally sparse; the map itself carries the navigation.
        titles = [
            ("安全底座", "守住当下，抵御风险", .15, "#35583f"),
            ("生活与责任", "平衡现在，照顾家人", .48, "#8b4a2e"),
            ("增长与传承", "积累未来，传承价值", .79, "#244d6a"),
        ]
        for title, sub, px, color in titles:
            x = r.left()+r.width()*px
            y = r.top()+r.height()*.16
            p.setPen(QColor(color)); p.setFont(QFont("Microsoft YaHei UI", 16, QFont.Weight.Bold))
            p.drawText(QRectF(x-92, y, 184, 28), Qt.AlignmentFlag.AlignCenter, title)
            p.setFont(QFont("Microsoft YaHei UI", 9)); p.drawText(QRectF(x-100, y+27, 200, 20), Qt.AlignmentFlag.AlignCenter, sub)

        # Family relationship arc uses quiet cameo silhouettes, never invented photos.
        portraits = [("家庭", .31), ("我", .40), ("配偶", .61), ("父母", .70)]
        p.setPen(QPen(QColor(164, 131, 83, 125), 1, Qt.PenStyle.DashLine))
        for index in range(len(portraits)-1):
            x1 = r.left()+r.width()*portraits[index][1]
            x2 = r.left()+r.width()*portraits[index+1][1]
            p.drawArc(QRectF(x1, r.top()+r.height()*.08, x2-x1, r.height()*.16), 0, 180*16)
        for label, px in portraits:
            center = QPointF(r.left()+r.width()*px, r.top()+r.height()*.12)
            p.setBrush(QColor(255,253,248,220)); p.setPen(QPen(QColor("#d9cdbd"), 1.5)); p.drawEllipse(center, 22, 22)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor("#9a8d7a"))
            p.drawEllipse(QPointF(center.x(), center.y()-5), 5, 5)
            p.drawEllipse(QRectF(center.x()-10, center.y()+2, 20, 11))
            p.setPen(QColor("#5b554a")); p.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold))
            p.drawText(QRectF(center.x()-32, center.y()+26, 64, 16), Qt.AlignmentFlag.AlignCenter, label)

        placement = {
            "cash": (.23, .43, "现", "#6f7f62"), "insurance": (.14, .58, "保", "#758a71"),
            "education": (.45, .37, "学", "#9c7c45"), "housing": (.40, .53, "居", "#8f7b5b"),
            "retirement": (.59, .55, "退", "#8c7654"), "equity": (.77, .43, "股", "#506f7f"),
            "bond": (.90, .53, "债", "#607987"), "gold": (.81, .62, "金", "#9c7f47"),
            "vehicle": (.50, .69, "车", "#8c7654"), "camera": (.71, .70, "摄", "#526d7e"),
        }
        nodes = []
        for item in self.data.get("nodes", []):
            spec = placement.get(item.get("node_id"))
            if spec:
                nodes.append((item, *spec))
        selected = self.data.get("selected", "education")
        for item, px, py, icon, accent in nodes:
            key, label = item["node_id"], item["title"]
            x = r.left()+r.width()*px; y = r.top()+r.height()*py
            hit = QRectF(x-67, y-40, 134, 86)
            self.node_rects.append((hit, item))
            active = key == selected or key == self.hovered_key
            # The landscape is the container. Only the icon receives a tiny
            # translucent medallion; labels and values sit directly on the scene.
            if active:
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(255, 249, 234, 105))
                p.drawEllipse(QPointF(x, y-19), 27, 27)
            p.setBrush(QColor(255,253,247,205)); p.setPen(QPen(QColor(accent), 1.2))
            p.drawEllipse(QPointF(x, y-19), 18, 18)
            p.setPen(QColor(accent)); p.setFont(QFont("Microsoft YaHei UI", 13, QFont.Weight.Bold))
            p.drawText(QRectF(x-20, y-29, 40, 20), Qt.AlignmentFlag.AlignCenter, icon)
            # A pale text halo protects readability without enclosing content.
            p.setPen(QPen(QColor(255,253,247,225), 3.2))
            p.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold))
            p.drawText(QRectF(x-66, y+4, 132, 19), Qt.AlignmentFlag.AlignCenter, label)
            p.setPen(QColor("#26352e"))
            p.drawText(QRectF(x-66, y+4, 132, 19), Qt.AlignmentFlag.AlignCenter, label)
            p.setPen(QPen(QColor(255,253,247,220), 3))
            p.setFont(QFont("Microsoft YaHei UI", 9))
            p.drawText(QRectF(x-70, y+24, 140, 18), Qt.AlignmentFlag.AlignCenter, self._node_value(key))
            p.setPen(QColor("#68675f"))
            p.drawText(QRectF(x-70, y+24, 140, 18), Qt.AlignmentFlag.AlignCenter, self._node_value(key))
            if key == selected:
                p.setPen(QPen(QColor(accent), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(x-18, y+46), QPointF(x+18, y+46))

        # Debt anchors are rendered separately so they are never mistaken for assets.
        debt = self.data.get("debt")
        if debt is not None and debt > 0:
            cards = max(Decimal(0), self.data.get("cards") or Decimal(0))
            loans = max(Decimal(0), self.data.get("loans") or Decimal(0))
            unclassified = max(Decimal(0), debt-cards-loans)
            debt_rows = [("信用卡", cards), ("贷款及其他", loans), ("未分类负债", unclassified)]
            debt_rows = [(label, value) for label, value in debt_rows if value > 0]
            for index, (label, val) in enumerate(debt_rows):
                px = .22 + index*.09
                x = r.left()+r.width()*px; y = r.bottom()-52
                p.setPen(QPen(QColor("#915239"), 4)); p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawArc(QRectF(x-12, y-25, 24, 25), 0, 180*16)
                p.setBrush(QColor("#a55e42")); p.setPen(Qt.PenStyle.NoPen)
                p.drawRect(QRectF(x-17, y-13, 34, 26))
                p.setPen(QColor("#fffaf3")); p.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
                p.drawText(QRectF(x-55, y+16, 110, 17), Qt.AlignmentFlag.AlignCenter, label)
                p.setFont(QFont("Microsoft YaHei UI", 8));
                p.drawText(QRectF(x-62, y+33, 124, 16), Qt.AlignmentFlag.AlignCenter, "-"+amount(val))

        # Connected institutions as quiet chips.
        platforms = self.data.get("platforms", [])[:4]
        chip_y = r.bottom()-23
        chip_w = 128
        total_w = len(platforms)*chip_w + max(0, len(platforms)-1)*18
        x0 = r.center().x()-total_w/2
        for i, name in enumerate(platforms):
            x = x0+i*(chip_w+18)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor("#7b8f7c")); p.drawEllipse(QPointF(x+7, chip_y+8), 4, 4)
            p.setPen(QColor("#514e48")); p.setFont(QFont("Microsoft YaHei UI", 8))
            p.drawText(QRectF(x+16, chip_y, chip_w-16, 17), Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter, name)

    def mousePressEvent(self, event):
        pos = event.position()
        for rect, payload in self.node_rects:
            if rect.contains(pos):
                if event.button() == Qt.MouseButton.RightButton:
                    self.nodeContextRequested.emit(payload, event.globalPosition().toPoint())
                else:
                    self.nodeClicked.emit(payload)
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        for rect, payload in self.node_rects:
            if rect.contains(event.position()):
                if self.hovered_key != payload["node_id"]:
                    self.hovered_key = payload["node_id"]
                    self.update()
                QToolTip.showText(event.globalPosition().toPoint(), payload.get("hover_summary", payload["title"]), self)
                return
        if self.hovered_key is not None:
            self.hovered_key = None
            self.update()
        QToolTip.hideText()
        super().mouseMoveEvent(event)


class FamilyExperience(CanvasBase):
    NODE_COPY = {
        "cash": "家庭流动性与应急缓冲",
        "medical": "医疗与突发健康支出的备用资金",
        "education": "教育目标资金与长期定投",
        "housing": "住房相关资产与安居责任",
        "retirement": "退休目标与长期复利积累",
        "support": "赡养父母及家庭责任准备",
        "equity": "股票、权益型基金及长期增长资产",
        "bond": "债券、债券基金与稳健固收资产",
        "gold": "黄金与贵金属分散配置",
        "insurance": "保障型与储蓄型保险记录",
    }

    def __init__(self, owner):
        super().__init__(owner, "experienceN")
        self.data = None
        self.selected_key = "equity"
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(10)
        top = QHBoxLayout()
        left = QVBoxLayout()
        self.value_label = QLabel("家庭净资产（元）"); self.value_label.setObjectName("sub")
        self.value = QLabel(); self.value.setObjectName("panoramaNet")
        left.addWidget(self.value_label); left.addWidget(self.value)
        top.addLayout(left); top.addStretch()
        self.health = QLabel("数据完整度待计算"); self.health.setObjectName("panoramaStatus")
        top.addWidget(self.health)
        layout.addLayout(top)

        self.canvas = FamilyCanvas(); self.canvas.nodeClicked.connect(self.activate_node)
        self.canvas.nodeContextRequested.connect(self.open_node_menu); layout.addWidget(self.canvas, 1)

        self.detail = QFrame(); self.detail.setObjectName("panoramaDetail")
        detail_layout = QHBoxLayout(self.detail); detail_layout.setContentsMargins(24, 18, 24, 18); detail_layout.setSpacing(24)
        icon = QLabel("◎"); icon.setObjectName("detailIcon"); detail_layout.addWidget(icon)
        copy = QVBoxLayout(); self.detail_title = QLabel("权益基金"); self.detail_title.setObjectName("detailTitle"); self.detail_copy = QLabel(self.NODE_COPY["equity"]); self.detail_copy.setObjectName("sub"); self.detail_copy.setWordWrap(True); copy.addWidget(self.detail_title); copy.addWidget(self.detail_copy); detail_layout.addLayout(copy, 2)
        metric = QVBoxLayout(); metric.addWidget(QLabel("当前记录")); self.detail_value = QLabel("未配置"); self.detail_value.setObjectName("detailValue"); metric.addWidget(self.detail_value)
        self.detail_meta = QLabel("UNKNOWN · 更新 UNKNOWN"); self.detail_meta.setObjectName("sub"); metric.addWidget(self.detail_meta); detail_layout.addLayout(metric, 1)
        actions = QVBoxLayout(); actions.addWidget(action("查看详情", self.open_selected, True)); actions.addWidget(action("添加 / 校准", owner.quick_upload)); detail_layout.addLayout(actions)
        layout.addWidget(self.detail)

    def _sum_matching(self, rows, predicate):
        values = [r["value"] for r in rows if r.get("value") is not None and predicate(r)]
        return sum(values, Decimal(0)) if values else None

    def _nodes_from_data(self, data):
        """Compatibility helper retained for audited callers.

        The live canvas consumes FamilyWealthViewModel; this helper likewise
        uses only exact stored categories and never name-based inference.
        """
        rows = data["assets"]["rows"]
        return {
            "cash": self._sum_matching(rows, lambda r: r.get("category") == "现金与存款"),
            "gold": self._sum_matching(rows, lambda r: r.get("category") == "黄金与贵金属"),
            "insurance": self._sum_matching(rows, lambda r: r.get("category") == "保险"),
            "housing": self._sum_matching(rows, lambda r: r.get("category") == "房地产与REITs"),
            "bond": self._sum_matching(rows, lambda r: r.get("category") == "债券与债权"),
            "equity": self._sum_matching(rows, lambda r: r.get("category") == "股票"),
            "education": None, "medical": None, "retirement": None, "support": None,
        }

    def select_node(self, payload):
        self.selected_key = payload["node_id"]
        self.selected_module = payload["module_id"]
        self.detail_title.setText(payload["title"])
        self.detail_copy.setText(payload.get("subtitle") or self.NODE_COPY.get(payload["node_id"], ""))
        self.detail_value.setText(amount(payload.get("amount")))
        self.detail_meta.setText(
            f"金额 {payload.get('amount_status', 'UNKNOWN')} · "
            f"分类 {payload.get('data_quality', 'UNKNOWN')} · "
            f"更新 {payload.get('updated_at') or 'UNKNOWN'}")
        if self.data:
            self.canvas.data["selected"] = self.selected_key
            self.canvas.update()
        if hasattr(self.owner, "ai_drawer"):
            self.owner.ai_drawer.set_context(node=payload["title"])

    def activate_node(self, payload):
        """V2.1 contract: a single click selects and opens the module."""
        self.select_node(payload)
        self.open_selected()

    def open_node_menu(self, payload, global_pos):
        menu = QMenu(self)
        menu.addAction("查看详情", lambda: (self.select_node(payload), self.open_selected()))
        menu.addAction("查看历史", lambda: self.owner.go_page(3))
        menu.addAction("让 AI 分析", lambda: self._ask_ai_about_node(payload))
        menu.addAction("刷新数据", self.owner.refresh)
        menu.addAction("导出", lambda: self.owner.statusBar().showMessage("导出入口已保留；请选择详情页中的可核验记录。", 6000))
        menu.exec(global_pos)

    def _ask_ai_about_node(self, payload):
        self.select_node(payload)
        if not self.owner.ai_dock.isVisible():
            self.owner.toggle_ai_drawer()
        self.owner.ai_drawer.chat.append(
            f"\n节点上下文：{payload['title']} · {amount(payload.get('amount'))} · "
            f"{payload.get('data_quality', 'UNKNOWN')}\nAI 建议与 Financial Truth 已分区显示；不会自动改账或配置。")

    def open_selected(self):
        self.owner.wealth_router.open(getattr(self, "selected_module", "goal_education"))

    def refresh(self, data):
        self.data = data
        truth=data["truth"]
        total, debt = truth["assets"], data["liabilities"]
        net = data["net_worth"]
        self.value_label.setText(data.get("coverage_label", "家庭净资产") + "（元）")
        self.value.setText(amount(data.get("display_total")))
        known_ratio = 0 if truth["missing"] else 1
        evidence = data.get("portfolio_evidence")
        if evidence:
            self.health.setText(f"截至 {evidence['snapshot_date']} · 总额 {evidence['totals_status']} · "
                f"穿透分类 {evidence['classification_status']} · 未知范围 {len(evidence['unknowns'])} 项")
        else:
            self.health.setText(f"Truth View {data['data_quality']} · 数据完整度 {known_ratio:.0%} · "
                f"待对账 {len(truth['suspense'])} 项")
        self.canvas.set_data({"total": total, "debt": debt,
            "cards": data.get("cards"), "loans": data.get("loans"),
            "net": net, "nodes": data["nodes"], "platforms": data["platforms"], "selected": self.selected_key})
        selected = next((node for node in data["nodes"] if node["node_id"] == self.selected_key), data["nodes"][0])
        self.selected_module = selected["module_id"]
        self.detail_title.setText(selected["title"])
        self.detail_copy.setText(selected.get("subtitle") or self.NODE_COPY.get(selected["node_id"], ""))
        self.detail_value.setText(amount(selected.get("amount")))
        self.detail_meta.setText(
            f"金额 {selected.get('amount_status', 'UNKNOWN')} · "
            f"分类 {selected.get('data_quality', 'UNKNOWN')} · "
            f"更新 {selected.get('updated_at') or 'UNKNOWN'}")


class ScenarioLane(QFrame):
    def __init__(self,title,accent=False):
        super().__init__(); self.setObjectName("scenarioAccent" if accent else "scenario"); layout=QVBoxLayout(self); self.title=QLabel(title); self.title.setObjectName("detailTitle"); layout.addWidget(self.title); self.summary=QLabel(); self.summary.setWordWrap(True); layout.addWidget(self.summary); layout.addStretch(); self.outcome=QLabel(); self.outcome.setObjectName("outcome"); self.outcome.setWordWrap(True); layout.addWidget(self.outcome)


class SandboxExperience(CanvasBase):
    def __init__(self,owner):
        super().__init__(owner,"experienceO"); layout=QVBoxLayout(self); layout.setContentsMargins(28,20,28,24); layout.setSpacing(15)
        title=QLabel("如果这样调整，会发生什么？"); title.setObjectName("heroTitle"); layout.addWidget(title)
        lanes=QHBoxLayout(); self.current=ScenarioLane("当前方案"); self.debt_first=ScenarioLane("先还负债",True); self.stable=ScenarioLane("增加稳健资产"); lanes.addWidget(self.current); lanes.addWidget(self.debt_first); lanes.addWidget(self.stable); layout.addLayout(lanes,1)
        controls=QFrame(); controls.setObjectName("simControls"); box=QGridLayout(controls); box.addWidget(QLabel("提前还贷金额"),0,0); self.repay=QSlider(Qt.Orientation.Horizontal); self.repay.setRange(0,100); self.repay.setValue(30); box.addWidget(self.repay,0,1); self.repay_value=QLabel(); box.addWidget(self.repay_value,0,2); box.addWidget(QLabel("市场压力测试"),1,0); self.market=QSlider(Qt.Orientation.Horizontal); self.market.setRange(-40,30); self.market.setValue(-20); box.addWidget(self.market,1,1); self.market_value=QLabel(); box.addWidget(self.market_value,1,2); layout.addWidget(controls)
        row=QHBoxLayout(); row.addWidget(action("打开组合解读",lambda:self.open_page(4),True)); row.addWidget(action("管理负债",lambda:self.open_page(7))); row.addStretch(); layout.addLayout(row); self.data=None; self.repay.valueChanged.connect(self.update_scenarios); self.market.valueChanged.connect(self.update_scenarios)

    def refresh(self,data): self.data=data; self.update_scenarios()

    def update_scenarios(self):
        if not self.data:return
        total = self.data["institutions"]["total"]
        debt = self.data["liabilities"]["total"]
        repay = cash_scenario(self.data, self.repay.value())
        self.repay_value.setText(amount(repay))
        self.market_value.setText(f"假设冲击 {self.market.value():+d}%")
        self.current.summary.setText(f"已知资产\n{amount(total)}\n\n已知负债\n{amount(debt)}")
        self.current.outcome.setText(f"净资产 {amount(known_net(self.data))}\n缺失账户余额时不输出完整净资产")
        self.debt_first.summary.setText(f"ESTIMATED · 已知现金比例试算\n{amount(repay)}")
        self.debt_first.outcome.setText("REVIEW_REQUIRED：未考虑备用金、费用及还贷条件；非执行方案")
        self.stable.summary.setText("UNKNOWN · IPS 尚未确认\n不自动设定个人配置比例")
        self.stable.outcome.setText("WAIT：缺少逐项风险敞口，暂不输出组合压力结果")


EXPERIENCE_QSS = """
QLabel { background: transparent; }
QPushButton[role="quiet"] { border: 1px solid rgba(100,110,105,0.25); border-radius: 13px; padding: 9px 15px; background: rgba(255,255,255,0.72); }
QPushButton[role="quiet"]:hover { border-color: #507968; background: #ffffff; }
QPushButton[role="primary"] { border: 0; border-radius: 13px; padding: 10px 17px; background: #203e34; color: white; font-weight: 700; }
QPushButton[role="primary"]:hover { background: #315d4e; }
QLabel#heroTitle { font-size: 28px; font-weight: 700; } QLabel#heroValue { font-size: 23px; font-weight: 700; } QLabel#detailTitle { font-size: 19px; font-weight: 700; } QLabel#sub { color: #858b8a; }
QWidget#experienceJ { background:#f7f2e9; color:#25231f; } QWidget#experienceJ QLabel#heroValue { color:#25231f; } QWidget#experienceJ QPushButton[role="primary"] { background:#315f6d; }
QWidget#experienceK { background:#17191d; color:#edf0f2; } QWidget#experienceK QLabel { color:#edf0f2; } QWidget#experienceK QLabel#sub { color:#9ea4ad; } QWidget#experienceK QPushButton[role="quiet"] { color:#eef0f2; background:#24272d; border-color:#444a53; } QWidget#experienceK QPushButton[role="primary"] { background:#d3b675; color:#17191d; }
QWidget#experienceL { background:#efe7dc; color:#372a28; } QWidget#experienceL QLabel#heroValue { color:#5c3236; } QFrame#vaultNav { background:#582f35; border-radius:18px; } QFrame#vaultNav QLabel,QFrame#vaultNav QPushButton { color:#fff3e7; } QFrame#vaultNav QPushButton { text-align:left; background:transparent; border:0; padding:14px; } QFrame#vaultNav QPushButton:hover { background:#75434a; } QFrame#vaultList,QFrame#vaultDetail { background:#fbf7ef; border:1px solid #d7c5ad; border-radius:18px; } QWidget#experienceL QListWidget { background:transparent; border:0; font-size:15px; } QWidget#experienceL QListWidget::item { padding:14px; border-bottom:1px solid #e7dbca; } QWidget#experienceL QListWidget::item:selected { background:#eadbc7; color:#5c3236; }
QWidget#experienceM { background:#e9e7e2; color:#222326; } QWidget#experienceM QFrame#answer { background:#fffdfa; border:1px solid #d8d4ce; border-radius:20px; } QWidget#experienceM QLineEdit { border-radius:19px; padding:15px 20px; border:1px solid #c9c7c2; background:#fff; } QWidget#experienceM QPushButton[role="primary"] { background:#2457dc; }
QWidget#experienceN { background:#f8f3e9; color:#27332e; } QWidget#experienceN QLabel#heroValue { color:#27332e; } QWidget#experienceN QPushButton[role="primary"] { background:#687f66; }
QWidget#experienceO { background:#f2f3f5; color:#18202a; } QFrame#scenario,QFrame#scenarioAccent { background:#fbfbfa; border:1px solid #dfe2e6; border-radius:20px; } QFrame#scenarioAccent { border:2px solid #2457dc; } QLabel#outcome { background:#e8f0eb; border-radius:13px; padding:14px; } QFrame#simControls { background:#fbfbfa; border:1px solid #dfe2e6; border-radius:17px; } QWidget#experienceO QPushButton[role="primary"] { background:#2457dc; }
"""


class WealthExperiencePage(QWidget):
    STYLE_OPTIONS = STYLE_OPTIONS

    def __init__(self, owner):
        super().__init__(); self.owner=owner; self.setStyleSheet(EXPERIENCE_QSS)
        layout=QVBoxLayout(self); layout.setContentsMargins(0,0,0,0); layout.setSpacing(0)
        self.stack=AnimatedStack(); self.views=[FamilyExperience(owner)]
        for view in self.views:self.stack.addWidget(view)
        layout.addWidget(self.stack,1)
        values=owner.ledger.settings(); self.stack.reduce_motion=values.get("reduce_motion","false")=="true"; self.stack.setCurrentIndex(0)
        if values.get("experience_style") != "N":
            owner.ledger.save_settings({"experience_style": "N"})

    def change_style(self,index):
        self.stack.setCurrentIndex(0); self.owner.ledger.save_settings({"experience_style":"N"})

    def change_motion(self,checked):
        self.stack.reduce_motion=checked; self.owner.pages.reduce_motion=checked; self.owner.ledger.save_settings({"reduce_motion":"true" if checked else "false"})

    def refresh(self):
        from src.services.family_wealth_view_model import FamilyWealthViewModelBuilder
        data=FamilyWealthViewModelBuilder(self.owner.db).build(self.owner.selected_day)
        for view in self.views:view.refresh(data)
