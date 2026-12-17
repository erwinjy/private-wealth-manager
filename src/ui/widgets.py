from decimal import Decimal
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QPainter, QColor, QPen, QPainterPath, QFont
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QFrame


def money(value):
    return "—" if value is None else f"{Decimal(str(value)):,.2f}"


class MetricCard(QFrame):
    def __init__(self, title, accent=False):
        super().__init__()
        self.setObjectName("heroCard" if accent else "metricCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        self.title = QLabel(title)
        self.title.setObjectName("metricTitle")
        self.value = QLabel("—")
        self.value.setObjectName("heroValue" if accent else "metricValue")
        self.note = QLabel("等待数据")
        self.note.setObjectName("metricNote")
        layout.addWidget(self.title)
        layout.addWidget(self.value)
        layout.addWidget(self.note)

    def update_value(self, value, note):
        self.value.setText(money(value))
        self.note.setText(note)


class LineChart(QWidget):
    def __init__(self):
        super().__init__()
        self.series = []
        self.setMinimumHeight(230)

    def set_series(self, series):
        self.series = series
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = self.rect().adjusted(70, 22, -30, -35)
        points = [v for _, _, items in self.series for _, v in items if v is not None]
        if not points:
            p.setPen(QColor("#87968f"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "导入真实快照后，这里将绘制资产轨迹")
            return
        low, high = min(points), max(points)
        spread = max(high-low, max(abs(high)*.03, 1))
        low -= spread*.15
        high += spread*.15
        all_days = sorted({d for _, _, items in self.series for d, _ in items})
        from datetime import date
        day_numbers = {d: date.fromisoformat(d).toordinal() for d in all_days}
        min_day, max_day = min(day_numbers.values()), max(day_numbers.values())
        def xpos(day):
            return bounds.left() + (day_numbers[day]-min_day) / max(max_day-min_day, 1) * bounds.width()
        p.setFont(QFont("Microsoft YaHei UI", 9))
        for i in range(5):
            y = bounds.top() + bounds.height()*i/4
            p.setPen(QPen(QColor("#e6ece8"), 1))
            p.drawLine(QPointF(bounds.left(), y), QPointF(bounds.right(), y))
            p.setPen(QColor("#8a9791"))
            p.drawText(QRectF(0, y-10, 60, 20), Qt.AlignmentFlag.AlignRight, f"{high-(high-low)*i/4:,.0f}")
        for idx, (label, color, items) in enumerate(self.series):
            p.setPen(QPen(QColor(color), 2.5, Qt.PenStyle.DashLine if idx else Qt.PenStyle.SolidLine))
            path = QPainterPath()
            started = False
            for day, value in items:
                if value is None:
                    started = False
                    continue
                point = QPointF(xpos(day), bounds.bottom()-(value-low)/(high-low)*bounds.height())
                if not started:
                    path.moveTo(point)
                    started = True
                else:
                    path.lineTo(point)
                p.drawEllipse(point, 3, 3)
            p.drawPath(path)
        p.setPen(QColor("#8a9791"))
        p.drawText(QRectF(bounds.left(), bounds.bottom()+12, 140, 20), all_days[0])
        p.drawText(QRectF(bounds.right()-140, bounds.bottom()+12, 140, 20), Qt.AlignmentFlag.AlignRight, all_days[-1])


class AllocationChart(QWidget):
    COLORS = ["#1c705a", "#87b8a3", "#c4a466", "#7e97ab", "#d3dcd5", "#b9a4bb"]
    def __init__(self):
        super().__init__()
        self.data = {}
        self.setMinimumHeight(245)

    def set_data(self, data):
        self.data = data
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        total = sum(float(v["value"]) for v in self.data.values())
        size = min(170, self.height()-40, self.width()*.45)
        rect = QRectF(15, (self.height()-size)/2, size, size)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#e8ede9"))
        p.drawEllipse(rect)
        angle = 90*16
        entries = sorted(self.data.items(), key=lambda item: Decimal(item[1]["value"]), reverse=True)
        for i, (name, value) in enumerate(entries):
            color = QColor(self.COLORS[i % len(self.COLORS)])
            share = float(value["value"])/total if total else 0
            p.setBrush(color)
            p.drawPie(rect, int(angle), -int(share*360*16))
            angle -= share*360*16
            y = 35+i*29
            p.drawRoundedRect(QRectF(size+40, y, 9, 9), 2, 2)
            p.setPen(QColor("#41564b"))
            p.drawText(QRectF(size+57, y-7, self.width()-size-65, 28), f"{name}  {share:.1%}")
            p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        inner = rect.adjusted(size*.22, size*.22, -size*.22, -size*.22)
        p.drawEllipse(inner)
        p.setPen(QColor("#50675b"))
        p.drawText(inner, Qt.AlignmentFlag.AlignCenter, "持仓配置" if total else "暂无数据")

