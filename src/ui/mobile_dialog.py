import io
import ipaddress
import json
import time
from datetime import datetime
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtNetwork import QNetworkInterface
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
    QLineEdit, QApplication, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QMessageBox)
from sqlalchemy import select
from src.models.entities import Account, ImportRecord
from src.services.mobile_upload import UploadServer

STATUS_NAMES = {"RECEIVED": "已收到 · 待识别", "PENDING": "已识别 · 待确认", "OCR_ERROR": "请人工核对"}


def lan_addresses():
    values = []
    for interface in QNetworkInterface.allInterfaces():
        if not interface.flags() & QNetworkInterface.InterfaceFlag.IsUp:
            continue
        for entry in interface.addressEntries():
            address = entry.ip().toString()
            try:
                ip = ipaddress.ip_address(address)
            except ValueError:
                continue
            if ip.version == 4 and ip.is_private and not ip.is_loopback and not ip.is_link_local:
                values.append((address, interface.humanReadableName()))
    return list(dict.fromkeys(values))


class PhoneTransferDialog(QDialog):
    def __init__(self, owner, *, server_factory=UploadServer, addresses=None):
        super().__init__(owner)
        self.owner = owner
        self.server = None
        self.open_inbox = False
        self.setWindowTitle("手机传图 · 扫码直传")
        self.setMinimumWidth(540)
        layout = QVBoxLayout(self)
        title = QLabel("手机选图，电脑接收")
        title.setObjectName("pageTitle")
        layout.addWidget(title)
        note = QLabel("1. 手机和电脑连接同一 Wi-Fi\n2. 手机相机扫码，用浏览器打开\n3. 选择账户和日期，从相册多选上传")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.addresses = addresses if addresses is not None else lan_addresses()
        self.network = QComboBox()
        for address, name in self.addresses:
            self.network.addItem(name + " · " + address, address)
        layout.addWidget(self.network)
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr.setMinimumHeight(285)
        layout.addWidget(self.qr)
        self.link = QLineEdit()
        self.link.setReadOnly(True)
        layout.addWidget(self.link)
        self.state = QLabel()
        self.state.setWordWrap(True)
        layout.addWidget(self.state)
        privacy = QLabel("仅在您自己的可信网络使用。链接 30 分钟有效，关闭此窗口即停止接收。\n"
                         "图片直接传到本机，不经过云端；局域网 HTTP 传输不提供 HTTPS 加密。")
        privacy.setWordWrap(True)
        privacy.setObjectName("subtitle")
        layout.addWidget(privacy)
        actions = QHBoxLayout()
        copy = QPushButton("复制链接")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.link.text()))
        actions.addWidget(copy)
        renew = QPushButton("重新生成二维码")
        renew.clicked.connect(self.start_receiver)
        actions.addWidget(renew)
        inbox = QPushButton("查看收件箱")
        inbox.setObjectName("primary")
        inbox.clicked.connect(self.finish_to_inbox)
        actions.addWidget(inbox)
        layout.addLayout(actions)
        help_text = QLabel("扫码打不开？检查是否连到同一 Wi-Fi；若 Windows 提示防火墙权限，仅允许专用网络。\n"
                           "多网卡或 VPN 环境可切换上方地址。来宾 Wi-Fi 的设备隔离可能阻止互通。")
        help_text.setWordWrap(True)
        help_text.setObjectName("subtitle")
        layout.addWidget(help_text)
        self.factory = server_factory
        self.network.currentIndexChanged.connect(self.render_qr)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_state)
        self.timer.start(1000)
        self.start_receiver()

    def start_receiver(self):
        self.stop_receiver()
        if not self.addresses:
            self.state.setText("未发现可用的局域网 IPv4 地址，请先连接 Wi-Fi 或网线后重新打开。")
            return
        try:
            # Import before opening a port, so a missing dependency cannot leave a hidden receiver.
            import qrcode
            self.server = self.factory(self.owner.db, addresses=[v[0] for v in self.addresses]).start()
            self.render_qr()
            self.update_state()
        except Exception as exc:
            self.stop_receiver()
            self.state.setText("暂时无法开启手机传图：" + str(exc))

    def render_qr(self, *args):
        if not self.server or not self.network.currentData():
            return
        import qrcode
        url = self.server.url(self.network.currentData())
        stream = io.BytesIO()
        qrcode.make(url).save(stream, format="PNG")
        pixmap = QPixmap()
        pixmap.loadFromData(stream.getvalue(), "PNG")
        self.qr.setPixmap(pixmap.scaled(280, 280, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation))
        self.link.setText(url)

    def update_state(self):
        if not self.server:
            return
        left = max(0, int(self.server.expires_at-time.monotonic()))
        # RC4: read mobile pending count through ApplicationService.
        count = self.owner.app.imports.count_mobile_pending() if hasattr(self.owner, 'app') else 0
        self.state.setText(f"接收中 · 剩余 {left//60:02d}:{left%60:02d} · 收件箱有 {count} 张手机截图待识别")
        if left == 0:
            self.stop_receiver()
            self.state.setText(f"二维码已过期。已收到的 {count} 张截图保留在电脑，可查看收件箱。")

    def finish_to_inbox(self):
        self.open_inbox = True
        self.accept()

    def stop_receiver(self):
        if self.server:
            self.server.stop()
            self.server = None
        if hasattr(self, "link"):
            self.link.clear()
            self.qr.clear()

    def done(self, result):
        self.timer.stop()
        self.stop_receiver()
        super().done(result)


class PhoneInboxDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.selected_ids = []
        self.account_id = None
        self.day = None
        self.setWindowTitle("手机收件箱")
        self.resize(850, 520)
        layout = QVBoxLayout(self)
        title = QLabel("截图已到，选一组开始核对")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        layout.addWidget(QLabel("一次选择同一账户、同一日期的截图；不同账户或日期请分批处理。"))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["账户", "截图日期", "接收时间", "状态", "图片编号"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        layout.addWidget(self.table)
        self.rows = []
        # RC4: read mobile inbox through ApplicationService.
        inbox = owner.app.imports.list_mobile_inbox(list(STATUS_NAMES)) if hasattr(owner, 'app') else []
        for item in inbox:
            self.rows.append((item["record_id"], item["account_id"], item["suggested_date"]))
            i = self.table.rowCount()
            self.table.insertRow(i)
            for col, value in enumerate([item["account_label"], item["suggested_date"],
                    item["received_at"][:16] if item["received_at"] else "",
                    STATUS_NAMES.get(item["status"], item["status"]),
                    str(item["record_id"])]):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                self.table.setItem(i, col, cell)
            self.table.setRowHeight(i, 40)
        if not self.rows:
            layout.addWidget(QLabel("还没有待处理的手机截图。点击主窗口“手机传图”开启扫码上传。"))
        actions = QHBoxLayout()
        same = QPushButton("选中同账户同日全部")
        same.clicked.connect(self.select_group)
        actions.addWidget(same)
        actions.addStretch()
        confirm = QPushButton("识别并打开确认表")
        confirm.setObjectName("primary")
        confirm.clicked.connect(self.choose)
        actions.addWidget(confirm)
        layout.addLayout(actions)

    def select_group(self):
        current = self.table.currentRow()
        if current < 0:
            current = 0
        if not self.rows:
            return
        from PySide6.QtCore import QItemSelectionModel
        group = self.rows[current][1:]
        self.table.clearSelection()
        for i, row in enumerate(self.rows):
            if row[1:] == group:
                self.table.selectionModel().select(self.table.model().index(i, 0),
                    QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)

    def choose(self):
        selected = sorted({index.row() for index in self.table.selectedIndexes()})
        if not selected:
            QMessageBox.information(self, "先选择截图", "请选择要识别和核对的截图。")
            return
        rows = [self.rows[i] for i in selected]
        if len({row[1:] for row in rows}) != 1:
            QMessageBox.warning(self, "请分批处理", "所选截图属于不同账户或日期，请每次只选择一组。")
            return
        self.selected_ids = [row[0] for row in rows]
        self.account_id, self.day = rows[0][1:]
        self.accept()
