"""User-facing import/review surface for the canonical transaction pipeline."""
from datetime import datetime,timezone
from pathlib import Path
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,QPlainTextEdit,
    QPushButton,QLineEdit,QFileDialog,QTableWidget,QTableWidgetItem,QHeaderView,QMessageBox)
from sqlalchemy import select,func
from src.models.entities import CanonicalTransaction,TransactionSource,JournalEntry
from src.services.transaction_pipeline import TransactionPipeline
from src.providers.imap_email import IMAPEmailProvider
from src.importers.transaction_file import read_transaction_file
from src.services.statement_ingestion import StatementIngestionService


class AutomationPage(QWidget):
    def __init__(self,owner):
        super().__init__();self.owner=owner;self.pipeline=TransactionPipeline(owner.db);layout=QVBoxLayout(self)
        title=QLabel('自动采集与对账');title.setObjectName('sectionTitle');layout.addWidget(title)
        note=QLabel('通知、信用卡邮件和正式账单先进入来源证据层；只有明确订单号才自动关联。模糊匹配必须人工批准，入账仍需确认。')
        note.setWordWrap(True);layout.addWidget(note)
        row=QHBoxLayout();self.scope=QLineEdit('personal');self.provider=QComboBox();self.provider.addItems([
            'ALIPAY_NOTIFICATION','WECHAT_NOTIFICATION','BANK_NOTIFICATION','CARD_EMAIL'])
        row.addWidget(QLabel('账本'));row.addWidget(self.scope);row.addWidget(QLabel('来源'));row.addWidget(self.provider);layout.addLayout(row)
        self.message=QPlainTextEdit();self.message.setPlaceholderText('粘贴一条通知或信用卡邮件正文；原文不会存入交易表。');self.message.setMaximumHeight(110);layout.addWidget(self.message)
        actions=QHBoxLayout();collect=QPushButton('解析并加入待核对');collect.clicked.connect(self.collect_message);actions.addWidget(collect)
        mail=QPushButton('从已配置邮箱只读采集');mail.clicked.connect(self.collect_email);actions.addWidget(mail)
        bill=QPushButton('导入正式 CSV / PDF 账单');bill.clicked.connect(self.collect_bill);actions.addWidget(bill);layout.addLayout(actions)
        self.status=QLabel();self.status.setWordWrap(True);layout.addWidget(self.status)
        self.table=QTableWidget(0,8);self.table.setHorizontalHeaderLabels(['ID','时间','商户','事件','金额','来源数','证据状态','入账'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch);layout.addWidget(self.table)
        confirm=QHBoxLayout();self.category=QComboBox();self.category.setEditable(True);self.category.addItems(['餐饮','交通','居住','购物','医疗','教育','娱乐','保险','待分类'])
        approve=QPushButton('确认选中交易并入账');approve.setObjectName('primary');approve.clicked.connect(self.approve);confirm.addWidget(QLabel('消费分类'));confirm.addWidget(self.category);confirm.addWidget(approve)
        refresh=QPushButton('刷新');refresh.clicked.connect(self.refresh);confirm.addWidget(refresh);layout.addLayout(confirm);self.refresh()

    def collect_message(self):
        try:
            result=self.pipeline.collect_message(self.scope.text().strip(),self.provider.currentText(),
                'manual-'+datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f'),self.message.toPlainText(),datetime.now(timezone.utc).isoformat())
            self.status.setText('已进入证据层：'+result['status']+'；分类：'+result['classification']['category']);self.message.clear();self.refresh()
        except Exception as exc:QMessageBox.warning(self,'未能导入',str(exc))

    def collect_email(self):
        result=IMAPEmailProvider().collect(None)
        if result.status!='CONNECTED':self.status.setText('Email：'+result.status+' · '+result.reason);return
        count=0;skipped=0
        for item in result.facts:
            try:
                self.pipeline.collect_message(self.scope.text().strip(),item['provider'],item['message_id'],item['subject']+'\n'+item['text'],item['received_at']);count+=1
            except ValueError:skipped+=1
        self.status.setText(f'邮箱只读采集完成：识别 {count} 条，跳过 {skipped} 封非账务或无法解析邮件');self.refresh()

    def collect_bill(self):
        path,_=QFileDialog.getOpenFileName(self,'选择正式账单','','账单文件 (*.pdf *.csv *.txt *.xlsx *.xls *.zip)')
        if path:self.collect_bill_path(path)

    def collect_bill_path(self,path):
        provider='ALIPAY' if '支付宝' in Path(path).name.upper() or 'ALIPAY' in Path(path).name.upper() else 'WECHAT'
        try:
            loaded=read_transaction_file(path)
            if loaded['format']=='PDF':
                service=StatementIngestionService(self.owner.db)
                preview=service.preview(path)
                answer=QMessageBox.question(self,'确认导入',
                    f"适配器：{preview['adapter']}\n页数：{preview['page_count']}\n"
                    f"源记录：{preview['record_count']}\n状态：{preview['status']}\n\n确认写入证据层？")
                if answer!=QMessageBox.StandardButton.Yes:return []
                result=service.import_file(path,source_id='UI:'+preview['source_file_sha256'][:16],confirmed=True)
                self.status.setText(f"PDF 已进入证据层：{result['source_event_count']} 条；"
                    f"canonical {result['canonical_event_count']} 条；总账 {result['ledger_entry_count']} 条。")
                self.refresh();return [result]
            content=loaded['text']
            rows=self.pipeline.collect_bill(self.scope.text().strip(),provider,content)
            self.status.setText(f'{provider} 正式账单已导入 {len(rows)} 行；请核对后入账。');self.refresh()
            return rows
        except Exception as exc:
            QMessageBox.warning(self,'账单未导入',str(exc));return []

    def refresh(self):
        self.rows=[]
        # RC4: read transactions through ApplicationService.
        self.rows = self.owner.app.transactions.list_all_with_sources()
        self.table.setRowCount(len(self.rows))
        for i,(tx,sources,entry) in enumerate(self.rows):
            evidence='LINKED' if sources and all(r.status=='LINKED' for r in sources) else 'REVIEW_REQUIRED'
            for j,value in enumerate([tx.id,tx.occurred_at,tx.merchant,tx.event_type,f'{tx.amount} {tx.currency}',len(sources),evidence,'POSTED' if entry else '待确认']):self.table.setItem(i,j,QTableWidgetItem(str(value)))

    def approve(self):
        row=self.table.currentRow()
        if row<0:return
        tx,sources,entry=self.rows[row]
        try:
            if entry:self.status.setText('该交易已经入账，分录不可修改。');return
            if any(source.status!='LINKED' for source in sources):self.pipeline.ledger.approve_transaction(tx.id)
            self.pipeline.post_confirmed(tx.id,self.category.currentText().strip() or '待分类')
            if tx.merchant!='待分类商户':self.pipeline.learn(tx.scope,tx.merchant,self.category.currentText())
            self.status.setText('已确认并生成平衡分录；来源证据继续保留。');self.refresh()
        except Exception as exc:QMessageBox.warning(self,'尚未入账',str(exc))
