"""V1 core configuration and truthful readiness, within the existing desktop layout."""
import json
from datetime import date,timedelta
from decimal import Decimal
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QLabel,QPushButton,QDialog,QFormLayout,
    QLineEdit,QComboBox,QCheckBox,QPlainTextEdit,QDialogButtonBox,QMessageBox,QHBoxLayout,
    QDoubleSpinBox,QGroupBox,QGridLayout,QScrollArea,QTableWidget,QTableWidgetItem,QHeaderView)
from src.longterm.versions import RevisionStore
from src.longterm.ips import IPS
from src.longterm.strategy_blueprint import (recommended_blueprint,validate_blueprint,TOP_LEVEL_LABELS,SUB_LEVEL_LABELS)
from src.providers.secrets import SecretStore
from src.providers.tushare import TushareProvider
from src.providers.imap_email import IMAPEmailProvider
from src.services.external_connections import test_email_connection,fetch_market_data,sync_position_market_data
from src.services.data_sources import DataSourceCenter
from src.services.instrument_identity import InstrumentIdentityService
from src.models.entities import CanonicalTransaction,TransactionSource,JournalEntry,MarketEvidence
from sqlalchemy import select,func,text


class IPSWizard(QDialog):
    """Simple, editable IPS editor with a recommended long-term strategy template."""
    TOP_ORDER=("GLOBAL_EQUITY","CNY_HIGH_QUALITY_BOND","GOLD","CASH_MANAGEMENT")
    SUB_ORDER=(
        ("GLOBAL_EQUITY",("A_SHARE_BROAD","HK_CHINA_VALUE","US_BROAD_QDII","OTHER_DEVELOPED_QDII","OTHER_EMERGING_QDII")),
        ("CNY_HIGH_QUALITY_BOND",("MEDIUM_GOV_POLICY_BOND","LONG_GOV_BOND","SHORT_BOND")),
        ("GOLD",("DOMESTIC_GOLD_ETF",)),
        ("CASH_MANAGEMENT",("MONEY_ULTRASHORT_CASH",)),
    )

    def __init__(self,owner):
        super().__init__(owner);self.owner=owner;self.setWindowTitle('核心投资策略 · IPS 确认 / 修订')
        self.resize(760,780);outer=QVBoxLayout(self);scroll=QScrollArea();scroll.setWidgetResizable(True)
        content=QWidget();layout=QVBoxLayout(content);scroll.setWidget(content);outer.addWidget(scroll);store=RevisionStore(owner.db)
        existing=store.active('IPS');values=existing['payload'] if existing else {}
        stored_strategy=store.active('STRATEGY_BLUEPRINT')
        blueprint=recommended_blueprint()
        if stored_strategy:
            try:blueprint=validate_blueprint(stored_strategy['payload'])
            except Exception:pass
        elif existing and set(values.get('target_allocation',{}))==set(self.TOP_ORDER):
            # Preserve an already-confirmed top-level IPS even if it predates the
            # separate strategy-blueprint revision. Scale the recommended leaves
            # proportionally so the editor opens without silently changing policy.
            from decimal import Decimal as _D
            for group in self.TOP_ORDER:
                old_target=blueprint['top_level'][group];new_target=_D(str(values['target_allocation'][group]))
                factor=(new_target/old_target) if old_target else _D(0)
                blueprint['top_level'][group]=new_target
                blueprint['sub_allocation'][group]={k:v*factor for k,v in blueprint['sub_allocation'][group].items()}

        intro=QLabel('推荐战略中枢：40% 股票 + 35% 人民币高质量债券 + 15% 黄金 + 10% 现金管理。\n'
                     '这是可修改的起点，不是不可变硬编码；只有你确认并保存后才成为当前 IPS。')
        intro.setWordWrap(True);layout.addWidget(intro)
        self.legacy_notice=QLabel('')
        if existing and set(values.get('target_allocation',{}))!=set(self.TOP_ORDER):
            self.legacy_notice.setText('检测到旧版 IPS：不会自动覆盖历史版本。保存本页后才启用新版战略分类。')
        elif existing and {k:Decimal(str(v)) for k,v in values['target_allocation'].items()}!=recommended_blueprint()['top_level']:
            self.legacy_notice.setText('当前为旧版或自定义 IPS：存在新版推荐核心策略，可选择修订。现有比例不会自动覆盖。')
        self.legacy_notice.setWordWrap(True);layout.addWidget(self.legacy_notice)

        form=QFormLayout();self.fields={}
        for key,label in [('version','本次版本名称'),('horizon_years','投资期限（年）'),('primary_goal','主要目标'),
            ('max_acceptable_drawdown','最大可接受回撤'),('emergency_fund_months_min','应急金至少覆盖月数'),
            ('rebalance_absolute_band','再平衡绝对偏离阈值'),('single_theme_max','单主题上限'),
            ('all_theme_max','全部主题上限'),('single_security_max','单证券上限'),('decision_cooling_hours','决策冷静期（小时）')]:
            field=QLineEdit(str(values.get(key,'')));self.fields[key]=field;form.addRow(label,field)
        layout.addLayout(form)

        top_group=QGroupBox('战略中枢 · 可直接修改（占长期投资资产）');top_grid=QGridLayout(top_group);self.top_spins={}
        for row,key in enumerate(self.TOP_ORDER):
            spin=self._percent_spin(blueprint['top_level'][key]*100);self.top_spins[key]=spin
            top_grid.addWidget(QLabel(TOP_LEVEL_LABELS[key]),row,0);top_grid.addWidget(spin,row,1)
            spin.valueChanged.connect(self._update_totals)
        self.top_total=QLabel();top_grid.addWidget(QLabel('合计'),len(self.TOP_ORDER),0);top_grid.addWidget(self.top_total,len(self.TOP_ORDER),1)
        layout.addWidget(top_group)

        sub_group=QGroupBox('内部配置 · 同样可修改（均为总资产占比）');sub_grid=QGridLayout(sub_group);self.sub_spins={};row=0
        for group,leaves in self.SUB_ORDER:
            title=QLabel(TOP_LEVEL_LABELS[group]);title.setStyleSheet('font-weight:700');sub_grid.addWidget(title,row,0,1,2);row+=1
            for leaf in leaves:
                spin=self._percent_spin(blueprint['sub_allocation'][group][leaf]*100);self.sub_spins[(group,leaf)]=spin
                sub_grid.addWidget(QLabel('  '+SUB_LEVEL_LABELS[leaf]),row,0);sub_grid.addWidget(spin,row,1)
                spin.valueChanged.connect(self._update_totals);row+=1
            summary=QLabel();self.sub_spins[(group,'__TOTAL__')]=summary;sub_grid.addWidget(QLabel('  小计'),row,0);sub_grid.addWidget(summary,row,1);row+=1
        advanced=QPushButton("展开 / 收起高级子配置");advanced.clicked.connect(lambda:sub_group.setVisible(not sub_group.isVisible()))
        layout.addWidget(advanced);sub_group.hide();layout.addWidget(sub_group)

        governance=QLabel('治理原则：平时只再平衡、不预测；5年允许小修；10年允许重新评估框架；30年检验实际购买力是否持续增长。')
        governance.setWordWrap(True);layout.addWidget(governance)
        reset=QPushButton('恢复推荐方案 40 / 35 / 15 / 10');reset.clicked.connect(self._reset_recommended);layout.addWidget(reset)

        tail=QFormLayout();self.frequency=QComboBox();self.frequency.addItems(['请选择','MONTHLY','QUARTERLY','ANNUALLY']);self.frequency.setCurrentText(values.get('review_frequency','请选择'));tail.addRow('常规复查频率',self.frequency)
        self.new_money=QCheckBox('优先用新增资金再平衡');self.new_money.setChecked(values.get('new_money_first',True if not existing else False));tail.addRow(self.new_money)
        self.confirm=QCheckBox('我已核对并确认：这是当前生效的个人投资政策');tail.addRow(self.confirm);layout.addLayout(tail)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save);buttons.rejected.connect(self.reject);outer.addWidget(buttons);self._update_totals()

    def _percent_spin(self,value):
        spin=QDoubleSpinBox();spin.setRange(0,100);spin.setDecimals(2);spin.setSingleStep(0.5);spin.setSuffix(' %');spin.setValue(float(value));return spin

    def _reset_recommended(self):
        self.confirm.setChecked(False)
        bp=recommended_blueprint()
        for key,spin in self.top_spins.items():spin.setValue(float(bp['top_level'][key]*100))
        for (group,leaf),widget in self.sub_spins.items():
            if leaf!='__TOTAL__':widget.setValue(float(bp['sub_allocation'][group][leaf]*100))
        self._update_totals()

    def _blueprint(self):
        top={k:str(Decimal(str(self.top_spins[k].value()))/100) for k in self.TOP_ORDER}
        sub={}
        for group,leaves in self.SUB_ORDER:
            sub[group]={leaf:str(Decimal(str(self.sub_spins[(group,leaf)].value()))/100) for leaf in leaves}
        return {'version':self.fields['version'].text().strip() or 'USER-STRATEGY',
                'governance':recommended_blueprint()['governance'],'top_level':top,'sub_allocation':sub}

    def _update_totals(self):
        if hasattr(self,'confirm'):self.confirm.setChecked(False)
        total=sum(spin.value() for spin in self.top_spins.values());self.top_total.setText(f'{total:.2f}%'+(' · OK' if abs(total-100)<0.005 else ' · 必须=100%'))
        for group,leaves in self.SUB_ORDER:
            subtotal=sum(self.sub_spins[(group,leaf)].value() for leaf in leaves);target=self.top_spins[group].value()
            self.sub_spins[(group,'__TOTAL__')].setText(f'{subtotal:.2f}% / 目标 {target:.2f}%'+(' · OK' if abs(subtotal-target)<0.005 else ' · 需调整'))

    def save(self):
        try:
            blueprint=validate_blueprint(self._blueprint())
            values={k:v.text().strip() for k,v in self.fields.items()}
            values.update(target_allocation={k:str(v) for k,v in blueprint['top_level'].items()},
                review_frequency=self.frequency.currentText(),new_money_first=self.new_money.isChecked(),confirmed=self.confirm.isChecked())
            IPS.from_dict(values)  # validate before writing either revision
            store=RevisionStore(self.owner.db);store.save_policy(values,blueprint)
            self.accept()
        except Exception as exc:QMessageBox.warning(self,'IPS 尚未保存',str(exc))


class CoreSettingsPage(QWidget):
    def __init__(self,owner):
        super().__init__();self.owner=owner;self.sources=DataSourceCenter(owner.db)
        self.sources.register(TushareProvider('EOD'),config_entry='TUSHARE_TOKEN')
        self.sources.register(IMAPEmailProvider(),config_entry='EMAIL_IMAP_HOST / EMAIL_USERNAME / EMAIL_PASSWORD')
        self.identities=InstrumentIdentityService(owner.db);layout=QVBoxLayout(self)
        title=QLabel('V1.0 核心配置与系统状态');title.setObjectName('sectionTitle');layout.addWidget(title)
        self.health=QLabel();self.health.setWordWrap(True);layout.addWidget(self.health)
        edit=QPushButton('修改核心投资策略 / IPS');edit.clicked.connect(self.edit_ips);layout.addWidget(edit)
        source_title=QLabel('数据源中心');source_title.setObjectName('sectionTitle');layout.addWidget(source_title)
        self.source_table=QTableWidget(0,8);self.source_table.setHorizontalHeaderLabels([
            'Provider','连接','数据质量','最近同步','最近成功','最近错误','覆盖范围','配置入口'])
        self.source_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.source_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers);layout.addWidget(self.source_table)
        form=QFormLayout();self.secret=QLineEdit();self.secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret.setPlaceholderText('仅写入系统 Keyring；不会进入数据库和 AI 上下文')
        form.addRow('Tushare Token',self.secret);layout.addLayout(form)
        self.email_host=QLineEdit();self.email_host.setPlaceholderText('例如 imap.example.com')
        self.email_user=QLineEdit();self.email_user.setPlaceholderText('邮箱账号')
        self.email_password=QLineEdit();self.email_password.setEchoMode(QLineEdit.EchoMode.Password);self.email_password.setPlaceholderText('邮箱应用专用密码')
        form.addRow('IMAP 主机',self.email_host);form.addRow('邮箱账号',self.email_user);form.addRow('邮箱应用密码',self.email_password)
        save=QPushButton('安全保存连接配置');save.clicked.connect(self.save_secret);layout.addWidget(save)
        connection=QFormLayout();self.market_day=QLineEdit((date.today()-timedelta(days=1)).isoformat())
        self.stock_symbol=QLineEdit('600519.SH');self.fund_symbol=QLineEdit('000001.OF')
        connection.addRow('连接测试日期',self.market_day);connection.addRow('股票代码',self.stock_symbol);connection.addRow('基金代码',self.fund_symbol);layout.addLayout(connection)
        actions=QHBoxLayout();email_test=QPushButton('测试邮箱连接');email_test.clicked.connect(self.test_email);actions.addWidget(email_test)
        stock_test=QPushButton('测试股票日线');stock_test.clicked.connect(lambda:self.test_market('EOD'));actions.addWidget(stock_test)
        fund_test=QPushButton('测试基金净值');fund_test.clicked.connect(lambda:self.test_market('NAV'));actions.addWidget(fund_test);layout.addLayout(actions)
        sync=QPushButton('同步全部已编码持仓，并设为 TUSHARE 行情源');sync.clicked.connect(self.sync_holdings);layout.addWidget(sync)
        self.connection_status=QLabel('尚未执行真实连接测试。测试结果不会显示邮件正文或 Token。');self.connection_status.setWordWrap(True);layout.addWidget(self.connection_status)
        layout.addWidget(QLabel('Tushare 当前适配中国内地股票日线和基金 NAV；无权限时显示 DISCONNECTED。日线/NAV 不标记为实时行情。'))
        identity_title=QLabel('待核验产品');identity_title.setObjectName('sectionTitle');layout.addWidget(identity_title)
        identity_note=QLabel('仅显示仍无可靠代码或存在冲突证据的产品。原始名称始终保留；确认代码不会修改策略分类。')
        identity_note.setWordWrap(True);layout.addWidget(identity_note)
        self.identity_table=QTableWidget(0,4);self.identity_table.setHorizontalHeaderLabels(['ID','原始名称','状态','候选代码 / 来源'])
        self.identity_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch);layout.addWidget(self.identity_table)
        identity_row=QHBoxLayout();self.identity_code=QLineEdit();self.identity_code.setPlaceholderText('为选中产品输入已核验标准代码')
        identity_row.addWidget(self.identity_code);confirm_identity=QPushButton('确认产品代码')
        confirm_identity.clicked.connect(self.confirm_identity);identity_row.addWidget(confirm_identity);layout.addLayout(identity_row)
        refresh=QPushButton('刷新状态');refresh.clicked.connect(self.refresh);layout.addWidget(refresh)
        layout.addStretch();self.refresh()

    def edit_ips(self):
        IPSWizard(self.owner).exec();self.refresh()

    def save_secret(self):
        try:
            values={'TUSHARE_TOKEN':self.secret.text().strip(),'EMAIL_IMAP_HOST':self.email_host.text().strip(),
                    'EMAIL_USERNAME':self.email_user.text().strip(),'EMAIL_PASSWORD':self.email_password.text()}
            if not any(values.values()):raise ValueError('没有需要保存的配置')
            store=SecretStore()
            for key,value in values.items():
                if value:store.set(key,value)
            self.owner.ledger.save_settings({'tushare_last_status':'UNTESTED','email_last_status':'UNTESTED'})
            self.secret.clear();self.email_host.clear();self.email_user.clear();self.email_password.clear();self.refresh()
        except Exception as exc:QMessageBox.warning(self,'配置尚未保存',str(exc))

    def test_email(self):
        self.owner.busy(lambda:test_email_connection(IMAPEmailProvider(),self.sources),
            lambda report:self.connection_done('Email',report,'email_last_status'),'正在只读测试 IMAP 邮箱连接…')

    def test_market(self,kind):
        symbol=self.stock_symbol.text() if kind=='EOD' else self.fund_symbol.text();day=self.market_day.text().strip()
        label='股票日线' if kind=='EOD' else '基金净值'
        self.owner.busy(lambda:fetch_market_data(self.owner.db,TushareProvider(kind),symbol,day,self.sources),
            lambda report:self.connection_done(label,report,'tushare_last_status'),'正在请求 Tushare '+label+'…')

    def sync_holdings(self):
        day=self.market_day.text().strip()
        self.owner.busy(lambda:sync_position_market_data(self.owner.db,day,lambda kind:TushareProvider(kind)),
            self.sync_done,'正在同步已编码持仓的股票日线与基金净值…')

    def connection_done(self,label,report,setting_key):
        self.owner.ledger.save_settings({setting_key:report['status']})
        detail=f"{label}：{report['status']}"
        if 'messages' in report:detail+=f" · 可读取 {report['messages']} 封邮件"
        if 'facts' in report:detail+=f" · 写入 {report['facts']} 条证据 · 证据状态 {','.join(report['evidence_statuses']) or 'UNKNOWN'}"
        if report.get('reason'):detail+=' · '+report['reason']
        self.connection_status.setText(detail);self.refresh()

    def sync_done(self,report):
        self.owner.ledger.save_settings({'tushare_last_status':report['status']})
        if report['facts']:
            self.owner.ledger.save_settings({'market_provider':'TUSHARE'})
            if hasattr(self.owner,'provider_choice'):
                self.owner.provider_choice.setCurrentText('TUSHARE')
        self.connection_status.setText(f"持仓同步：{report['status']} · 请求 {report['requested']} 个代码 · 写入 {report['facts']} 条证据 · 失败 {len(report['failures'])} 个"+((' · '+report['reason']) if report.get('reason') else ''))
        self.refresh();self.owner.refresh()

    def confirm_identity(self):
        row=self.identity_table.currentRow()
        if row<0:return
        try:
            instrument_id=int(self.identity_table.item(row,0).text());code=self.identity_code.text().strip()
            if not code:raise ValueError('请输入经账单或官方资料核验的标准代码')
            now=__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat()
            self.identities.add_evidence(instrument_id,code=code,source='USER_CONFIRMED',available_at=now,
                valid_until='9999-12-31T23:59:59+00:00',verified=True)
            self.identities.resolve(instrument_id,code,source='USER_CONFIRMED')
            self.identity_code.clear();self.refresh();self.owner.refresh()
        except Exception as exc:QMessageBox.warning(self,'产品代码未确认',str(exc))

    def refresh(self):
        # RC4: read diagnostic counters through ApplicationService.
        diag = self.owner.app.wealth.get_diagnostics() if hasattr(self.owner, 'app') else {}
        counts=[diag.get('transactions',0),diag.get('transaction_sources',0),diag.get('journal_entries',0)]
        market_count=diag.get('market_evidence',0)
        schema=diag.get('schema_version',0)
        revisions=RevisionStore(self.owner.db);ips=revisions.active('IPS');strategy=revisions.active('STRATEGY_BLUEPRINT')
        from src.services.strategy_view import strategy_summary
        summary=strategy_summary(self.owner.db,getattr(self.owner,'account_id',None),getattr(self.owner,'selected_day',date.today().isoformat()))
        settings=self.owner.ledger.settings()
        token=bool(SecretStore().get('TUSHARE_TOKEN'))
        email_ready=all(SecretStore().get(key) for key in ('EMAIL_IMAP_HOST','EMAIL_USERNAME','EMAIL_PASSWORD'))
        sources=self.sources.statuses();self.source_table.setRowCount(len(sources))
        for i,row in enumerate(sources):
            values=[row['name'],row['connection_status'],row['data_status'],row['last_sync_at'] or '—',
                row['last_success_at'] or '—',row['last_error'] or '—',', '.join(row['coverage']) or '—',row['config_entry'] or '—']
            for j,value in enumerate(values):self.source_table.setItem(i,j,QTableWidgetItem(str(value)))
        now=__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat()
        pending=self.identities.pending(now);self.identity_table.setRowCount(len(pending))
        for i,row in enumerate(pending):
            candidates=', '.join(f"{e['code']} ({e['source']})" for e in row['evidence']) or '无已核验证据'
            for j,value in enumerate([row['instrument_id'],row['original_name'],row['status'],candidates]):
                self.identity_table.setItem(i,j,QTableWidgetItem(str(value)))
        self.health.setText(f'发布状态：DEVELOPMENT · V1.0 尚未通过发布门禁\n数据库版本：{schema}\n'
            f'新交易 / 来源证据 / 总账分录：{counts[0]} / {counts[1]} / {counts[2]}\n'
            f'{summary}\n'
            f'IPS：{ips["version"] if ips else "UNKNOWN · 尚未确认"}\n'
            f'核心战略：{strategy["version"] if strategy else "未保存 · 可在上方修改"} · 推荐起点 40/35/15/10\n'
            f'Market / Fund NAV：{settings.get("tushare_last_status","UNTESTED") if token else "DISCONNECTED"} · 已存证据 {market_count}\n'
            f'Email：{settings.get("email_last_status","UNTESTED") if email_ready else "DISCONNECTED"} · News / LLM 决策：DISCONNECTED\n'
            '总账：已实现独立入账服务；旧快照未自动转为期初分录\n'
            '决策记录与复盘：Provider 驱动链路已实现；真实决策取决于行情、研究证据与已确认 IPS\n'
            'Android 离线队列 / 支付宝微信正式 CSV：已实现 · 真机与真实账单待连接验证\n'
            '基础测试报告见 docs；真实服务、代码签名与真机发布验收待完成')
