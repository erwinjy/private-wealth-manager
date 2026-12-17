"""Durable platform-confirmed inbox processing around existing Schema-14 ports.

Original receipt type/account/hash/file are retained. Only a namespaced job
projection is added to receipt metadata. Monetary facts use existing evidence,
snapshot and GeneralLedger APIs; no financial rule/schema is redefined here.
"""
from datetime import date,datetime,timedelta,timezone
from decimal import Decimal
import copy,hashlib,json,re,threading,uuid
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.application.services.client_accounts import ClientAccountsService,digest
from src.application.services.client_first_member import ClientFirstMemberService
from src.application.services.client_inbox import ClientInboxService
from src.application.services.client_transactions import confirmed_transaction
from src.importers.automatic_sources import PLATFORMS,VERSION,instant,money,parse_source,platform_code
from src.models.entities import (Account,AuditLog,CanonicalTransaction,ImportRecord,Instrument,
    JournalEntry,JournalLine,PositionSnapshot,RawEventEvidence,Snapshot,StatementSourceEvidence)
from src.recognition.offline_import import ExtractionError
from src.services.general_ledger import GeneralLedger,canonical_json,normalize_event
from src.services.statement_ingestion import file_sha256

JOB='platform_import_v1'
ACTIVE={'QUEUED','RECOGNIZING','SYNCING'}
MESSAGES={
 'WAITING_PLATFORM':'请确认文件来自哪个平台。','QUEUED':'已排队，等待本地识别。',
 'RECOGNIZING':'正在 NAS 本地识别文件。','SYNCING':'正在校验重复并同步数据。',
 'SYNCED':'已同步完成。','NEEDS_ATTENTION':'部分内容需要补充，已识别的正常内容已处理。',
 'FAILED':'本次处理未完成，原文件已保留。',
 'NO_FINANCIAL_DATA':'没有识别出交易、余额或持仓。请上传账单或清晰的资产页面。',
 'UNSUPPORTED_TABLE_LAYOUT':'未找到可识别的账单表头。请上传平台导出的原始账单。',
 'UNSUPPORTED_PDF_LAYOUT':'这个 PDF 的版式暂无法可靠读取。请改用平台导出的表格或清晰截图。',
 'PLATFORM_MISMATCH':'文件显示的平台与所选平台不同，请重新选择。',
 'SNAPSHOT_DATE_REQUIRED':'资产页面没有明确日期，请补充这份资料对应的日期。',
 'SNAPSHOT_DATE_CONFLICT':'补充日期与文件中的日期不同，请核对。',
 'DATE_UNCLEAR':'交易日期或时间不清楚，请查看原文件后补充。',
 'AMOUNT_UNCLEAR':'金额不够清楚，请上传更清晰的文件或核对这条金额。',
 'CURRENCY_UNCLEAR':'币种不明确或暂不支持，请核对原文件；本次没有把它当成人民币计入。',
 'AMOUNT_OR_TRANSACTION_ID_UNCLEAR':'金额或交易单号识别不够可靠，请核对这条记录。',
 'DIRECTION_UNCLEAR':'无法确定是收入还是支出，请核对这条记录。',
 'AMOUNT_DIRECTION_CONFLICT':'金额正负与收支方向不一致，请核对。',
 'TRANSACTION_ID_UNCLEAR':'没有可靠的交易单号，暂不计入，避免重复记账。',
 'TRANSACTION_STATUS_UNCLEAR':'无法确认这笔交易是否成功，暂不计入。',
 'TRANSACTION_PURPOSE_UNCLEAR':'这笔可能是转账、理财或还款，需要补充交易用途。',
 'FUNDING_ACCOUNT_REQUIRED':'无法确定实际付款或收款账户，请选择对应账户。',
 'COUNTERPART_ACCOUNT_REQUIRED':'这笔是账户间转账，请选择另一端账户。',
 'TRANSACTION_CONFLICT':'同一交易单号已有不同金额、日期或用途，已保留原数据，请核对。',
 'UNRESOLVED_PRIOR_EVIDENCE':'这笔交易已有待核对的来源，本次没有重复记账。',
 'SNAPSHOT_VALUE_CONFLICT':'资产金额之间存在冲突，本次没有覆盖已有数据。',
 'HOLDING_UNCLEAR':'一项持仓识别不清楚，请上传更清晰的持仓页面。',
 'HOLDING_DUPLICATE_OR_OVERLAP':'多页持仓中存在重复产品，请拆分或补充完整导出文件。',
 'EARNINGS_DATE_UNCLEAR':'昨日收益的对应日期不明确，其他数据可继续同步。',
 'SCANNED_TABLE_REQUIRES_CHECK':'扫描表格已提取，交易单号和金额仍需核对。',
 'SOURCE_ALREADY_IMPORTED_REVIEW':'这份文件已有旧流程导入记录，请先核对，避免再次记账。',
 'SOURCE_CHANGED':'文件校验不一致，已停止同步。原文件需要检查。',
 'ACCOUNT_CHANGED':'接收账户已停用或资料发生变化，请重新确认账户。',
 'LOCAL_RECOGNITION_COMPONENT_INVALID':'本地识别组件校验失败，请到运维与更新检查软件。',
 'LOCAL_RECOGNITION_RUNTIME_PLATFORM_REQUIRED':'当前服务缺少适用的本地识别运行环境。',
 'LOCAL_RECOGNITION_TIMED_OUT':'本地识别超时，可以拆分文件或重试。',
 'LOCAL_RECOGNITION_FAILED':'本地识别未成功，请重试或换用更清晰的文件。',
 'DOCUMENT_TOO_COMPLEX':'文件页数、像素或表格行数过多，请拆分后上传。',
 'DOCUMENT_PASSWORD_REQUIRED':'文件需要密码，请先在自己的设备上导出无密码副本。',
 'SPREADSHEET_FORMULA_REQUIRES_VALUES':'表格含公式，请导出仅含数值的账单副本再上传。',
 'UNSUPPORTED_FILE_CONTENT':'文件内容与格式不符，或含不支持的内容，请使用原始导出文件。',
 'NO_READABLE_TEXT':'没有识别到清晰文字，请重新拍摄或上传原图。',
 'PROCESS_INTERRUPTED':'上次处理已中断，系统将继续处理，已同步记录不会重复计入。',
 'ROW_UNCLEAR':'这条记录信息不完整，请核对原文件。',
 'REFUND_REFERENCE_REQUIRED':'退款缺少独立流水标识，暂不重复计入，请核对退款记录。',
}

def now():return datetime.now(timezone.utc).isoformat()

def public_issue(value):
    code=value.get('code','ROW_UNCLEAR')
    return {'code':code,'locator':str(value.get('locator','file'))[:160],
            'message':MESSAGES.get(code,MESSAGES['ROW_UNCLEAR'])}

class AutomaticImportService:
    def __init__(self,db,*,parser=None):
        self.db=db;self.inbox=ClientInboxService(db);self.parser=parser or parse_source
        self.wake=threading.Event();self.stop=threading.Event();self.worker=None

    def accounts(self,session,identity):
        values=session.scalars(ClientAccountsService.query(identity['financial_scope']).where(Account.active.is_(True)).order_by(Account.id).limit(201)).all()
        if len(values)>200:raise ValueError('ACCOUNT_SELECTOR_LIMIT')
        return values

    def platforms(self,*,identity):
        identity=ClientAccountsService.identity(identity)
        with self.db.session() as s:
            ClientFirstMemberService.binding(s,identity)
            accounts=self.accounts(s,identity)
            values={code:{'code':code,'label':label,'accounts':[]} for code,label in PLATFORMS.items()}
            for account in accounts:
                code=platform_code(account.platform)
                entry=values.setdefault(code,{'code':code,'label':account.platform,'accounts':[]})
                entry['accounts'].append({'id':account.id,'name':account.alias or account.name,
                    'platform':account.platform,'currency':account.currency})
            return {'platforms':list(values.values()),'processing_location':'NAS_LOCAL',
                    'external_uploads':False,'batch_limit':20}

    def _public(self,row,account,*,detail=False):
        from pathlib import Path
        meta=json.loads(row.raw_json);job=meta.get(JOB,{})
        state=job.get('state','WAITING_PLATFORM')
        value={'item_id':row.id,'filename_safe':Path(meta['filename']).name,'mime_type':meta['mime_type'],
            'size':meta['size'],'received_at':row.parsed_at,'state':state,'message':MESSAGES.get(state,MESSAGES['FAILED']),
            'suggested_platform':platform_code(account.platform),'platform':job.get('selection',{}).get('platform'),
            'platform_label':account.platform,'account_id':job.get('selection',{}).get('account_id',row.account_id),
            'account_name':account.alias or account.name,'updated_at':job.get('updated_at'),
            'result':job.get('result'), 'issues':[public_issue(x) for x in job.get('issues',[])[:100]],
            'can_retry':state in ('FAILED','NEEDS_ATTENTION')}
        if state=='NEEDS_ATTENTION' and not (job.get('result') or {}).get('ledger_entry_ids') and not (job.get('result') or {}).get('snapshot_ids'):
            value['message']='有信息需要补充，本次尚未同步财务数据。原文件已保留。'
        if detail:
            parsed=job.get('parsed') or {}
            value['extraction']={'kind':parsed.get('kind'),'snapshot':parsed.get('snapshot'),
                'records':[{k:record.get(k) for k in ('record_key','locator','occurred_at','external_id','amount',
                    'currency','nature','event_type','merchant','payment_method','issue_code')}
                    for record in parsed.get('records',[])[:5000]]}
            value['effective_date']=job.get('selection',{}).get('effective_date')
        return value

    def page(self,*,identity,cursor=0,limit=50):
        identity=ClientAccountsService.identity(identity)
        if type(cursor)is not int or cursor<0 or type(limit)is not int or not 1<=limit<=50:raise ValueError('BOUNDED_PAGE_REQUIRED')
        with self.db.session() as s:
            ClientFirstMemberService.binding(s,identity)
            rows=s.scalars(self.inbox.query(identity['financial_scope']).where(ImportRecord.id>cursor).order_by(ImportRecord.id).limit(limit+1)).all()
            return {'items':[self._public(row,s.get(Account,row.account_id)) for row in rows[:limit]],
                    'next_cursor':rows[limit-1].id if len(rows)>limit else None}

    def detail(self,*,identity,item_id):
        identity=ClientAccountsService.identity(identity)
        with self.db.session() as s:
            ClientFirstMemberService.binding(s,identity);row=self.inbox.receipt(s,identity,item_id)
            return self._public(row,s.get(Account,row.account_id),detail=True)

    def submit(self,*,identity,item_ids,platform,account_id=None,effective_date=None,corrections=None,retry=False):
        identity=ClientAccountsService.identity(identity)
        if not isinstance(item_ids,list) or not 1<=len(item_ids)<=20 or len(set(item_ids))!=len(item_ids) or any(type(i)is not int or i<1 for i in item_ids):
            raise ValueError('BOUNDED_BATCH_REQUIRED')
        if effective_date and date.fromisoformat(effective_date).isoformat()!=effective_date:raise ValueError('INVALID_DATE')
        corrections=copy.deepcopy(corrections or {})
        if len(corrections)>100 or (corrections and len(item_ids)!=1):raise ValueError('BOUNDED_CORRECTIONS_REQUIRED')
        with confirmed_transaction(self.db) as s:
            ClientFirstMemberService.binding(s,identity,lock=True)
            # Validate the ENTIRE selection before creating any durable jobs.
            rows=[self.inbox.receipt(s,identity,i) for i in item_ids]
            accounts=self.accounts(s,identity)
            candidates=[a for a in accounts if platform_code(a.platform)==platform]
            if not candidates:raise ValueError('PLATFORM_ACCOUNT_REQUIRED')
            allowed={a.id:a for a in accounts}
            for correction in corrections.values():
                for key in ('payment_account_id','counterpart_account_id'):
                    if correction.get(key) is not None and correction[key] not in allowed:raise LookupError('account unavailable')
                if correction.get('amount') is not None:
                    if Decimal(money(correction['amount']))<=0:raise ValueError('AMOUNT_UNCLEAR')
                if correction.get('occurred_at') is not None:instant(correction['occurred_at'])
                if correction.get('external_id') is not None and not re.fullmatch('[A-Za-z0-9_-]{8,80}',correction['external_id']):raise ValueError('TRANSACTION_ID_UNCLEAR')
                if correction.get('event_type') not in (None,'INCOME','CASH_EXPENSE','REFUND','INTERNAL_TRANSFER'):raise ValueError('INVALID_PURPOSE')
            resolved=[]
            for row in rows:
                if account_id is not None:
                    target=next((a for a in candidates if a.id==account_id),None)
                else:
                    target=next((a for a in candidates if a.id==row.account_id),None)
                    if target is None and len(candidates)==1:target=candidates[0]
                if target is None:raise ValueError('ACCOUNT_SELECTION_REQUIRED')
                self.inbox.path(row)
                resolved.append((row,target))
            result=[]
            for row,target in resolved:
                meta=json.loads(row.raw_json);prior=meta.get(JOB)
                previous=(prior or {}).get('selection',{})
                merged=copy.deepcopy(previous.get('corrections',{}))
                unresolved={i.get('locator') for i in (prior or {}).get('issues',[])}
                completed=bool(((prior or {}).get('result') or {}).get('ledger_entry_ids') or ((prior or {}).get('result') or {}).get('snapshot_ids'))
                for key,fields in corrections.items():
                    updated={**merged.get(key,{}),**fields}
                    if completed and key not in unresolved and updated!=merged.get(key,{}):
                        raise ValueError('IMPORTED_RECORD_REQUIRES_CORRECTION')
                    merged[key]=updated
                if len(merged)>100:raise ValueError('BOUNDED_CORRECTIONS_REQUIRED')
                selected_date=effective_date or previous.get('effective_date')
                if ((prior or {}).get('result') or {}).get('snapshot_ids') and selected_date!=previous.get('effective_date'):
                    raise ValueError('IMPORTED_RECORD_REQUIRES_CORRECTION')
                selection={'platform':platform,'account_id':target.id,'effective_date':selected_date,
                    'account_fingerprint':ClientAccountsService.item(target,identity['financial_scope'])['metadata_fingerprint'],
                    'corrections':merged}
                if prior and prior['selection']==selection:
                    if prior['state'] in ACTIVE or prior['state']=='SYNCED' or not retry:
                        result.append(self._public(row,s.get(Account,row.account_id)));continue
                if prior and prior['state'] in ACTIVE:raise ValueError('PROCESSING_ALREADY_STARTED')
                if prior and ((prior.get('result') or {}).get('ledger_entry_ids') or (prior.get('result') or {}).get('snapshot_ids')) and any(
                    prior['selection'][k]!=selection[k] for k in ('platform','account_id')):
                    raise ValueError('IMPORTED_SOURCE_REASSIGNMENT_REQUIRES_CORRECTION')
                job={'state':'QUEUED','selection':selection,'identity':{k:identity[k] for k in ('household_id','financial_scope','user_id')},
                    'requested_at':now(),'updated_at':now(),'attempt':(prior or {}).get('attempt',0)+1,
                    'lease_until':None,'token':None,'issues':[], 'result':(prior or {}).get('result')}
                meta[JOB]=job;row.raw_json=json.dumps(meta,ensure_ascii=False,sort_keys=True)
                s.add(AuditLog(action='PLATFORM_IMPORT_AUTHORIZED',payload=canonical_json({
                    'item_id':row.id,'file_sha256':row.source_path_or_hash,'selection':selection,
                    'actor':identity['user_id'],'recorded_at':job['requested_at'],
                    'consent':'CONFIRM_PLATFORM_AND_SYNC','attempt':job['attempt']})))
                result.append(self._public(row,s.get(Account,row.account_id)))
        self.wake.set()
        return {'items':result}

    def _claim(self,item_id):
        with confirmed_transaction(self.db) as s:
            # Receipt locking is sufficient here; the household lock is acquired
            # only during the short final write, never while OCR is running.
            row=s.scalar(select(ImportRecord).where(ImportRecord.id==item_id,ImportRecord.source_type=='s05_inbox').with_for_update())
            if not row:return None
            meta=json.loads(row.raw_json);job=meta.get(JOB)
            if not job or job['state'] not in ACTIVE:return None
            if job['state']!='QUEUED' and job.get('lease_until') and datetime.fromisoformat(job['lease_until'])>datetime.now(timezone.utc):return None
            try:path,_=self.inbox.path(row)
            except (ValueError,OSError):
                job.update(state='FAILED',updated_at=now(),lease_until=None,issues=[{'code':'SOURCE_CHANGED','locator':'file'}])
                meta[JOB]=job;row.raw_json=json.dumps(meta,ensure_ascii=False,sort_keys=True)
                return None
            job['state']='RECOGNIZING';job['token']=uuid.uuid4().hex;job['updated_at']=now()
            job['lease_until']=(datetime.now(timezone.utc)+timedelta(minutes=4)).isoformat()
            meta[JOB]=job;row.raw_json=json.dumps(meta,ensure_ascii=False,sort_keys=True)
            return copy.deepcopy(job),path,meta['mime_type'],row.source_path_or_hash

    def _funding(self,s,identity,selection,record):
        accounts=self.accounts(s,identity);allowed={a.id:a for a in accounts}
        correction=selection['corrections'].get(record['record_key'],{})
        if correction.get('payment_account_id') in allowed:return allowed[correction['payment_account_id']]
        target=allowed.get(selection['account_id'])
        if target is None:raise ValueError('ACCOUNT_CHANGED')
        if selection['platform'] not in ('ALIPAY','WECHAT'):return target
        method=record.get('payment_method','')
        wallet_words=('账户余额','支付宝余额','余额') if selection['platform']=='ALIPAY' else ('零钱',)
        if method in wallet_words:return target
        if not method:raise ValueError('FUNDING_ACCOUNT_REQUIRED')
        # Match an explicitly named bank and last four digits, never just a
        # generic word such as "bank card" or an amount/date coincidence.
        digits=re.search(r'(?<!\d)(\d{4})(?!\d)',method)
        matches=[a for a in accounts if a.id!=target.id and a.currency==record['currency'] and
            a.platform and a.platform in method and digits and a.last4==digits.group(1)]
        if len(matches)==1:return matches[0]
        raise ValueError('FUNDING_ACCOUNT_REQUIRED')

    def _transaction(self,s,identity,selection,record,source,row,recorded_at):
        correction=selection['corrections'].get(record['record_key'],{})
        record=copy.deepcopy(record)
        for key in ('amount','occurred_at','external_id','event_type'):
            if correction.get(key) is not None:record[key]=correction[key]
        if correction:
            resolved={'AMOUNT_UNCLEAR':'amount','DATE_UNCLEAR':'occurred_at','TRANSACTION_ID_UNCLEAR':'external_id',
                      'TRANSACTION_PURPOSE_UNCLEAR':'event_type','FUNDING_ACCOUNT_REQUIRED':'payment_account_id'}
            code=record.get('issue_code')
            if resolved.get(code) in correction:record['issue_code']=None
            if code in ('SCANNED_TABLE_REQUIRES_CHECK','AMOUNT_OR_TRANSACTION_ID_UNCLEAR') and {'amount','occurred_at','external_id'}<=correction.keys():record['issue_code']=None
        if record.get('issue_code'):raise ValueError(record['issue_code'])
        if not record.get('external_id'):raise ValueError('TRANSACTION_ID_UNCLEAR')
        amount=Decimal(money(record['amount']))
        if amount<=0:raise ValueError('AMOUNT_UNCLEAR')
        occurred=instant(record['occurred_at']);funding=self._funding(s,identity,selection,record)
        if funding.currency!=record['currency']:raise ValueError('FUNDING_ACCOUNT_REQUIRED')
        kind=record['event_type']
        if kind not in ('INCOME','CASH_EXPENSE','REFUND','INTERNAL_TRANSFER','DIVIDEND'):
            raise ValueError('TRANSACTION_PURPOSE_UNCLEAR')
        if kind=='REFUND' and not correction.get('event_type'):
            raise ValueError('REFUND_REFERENCE_REQUIRED')
        reference=selection['platform'].lower()+':'+record['external_id']
        if kind=='REFUND':reference+=':refund'
        existing=s.scalar(select(CanonicalTransaction).where(CanonicalTransaction.scope==identity['financial_scope'],
            CanonicalTransaction.identity==reference).limit(1))
        if existing is None:
            # Recognize deterministic references emitted by the previous PDF
            # source adapter. Do not create a second event for the same order.
            legacy=s.scalars(select(CanonicalTransaction).where(CanonicalTransaction.scope==identity['financial_scope'],
                CanonicalTransaction.identity.contains('trade:'+record['external_id']+':',autoescape=True)).limit(3)).all()
            if len(legacy)>1:raise ValueError('TRANSACTION_CONFLICT')
            if legacy:existing=legacy[0];reference=existing.identity
        event={'event_type':kind,'amount':format(amount,'f'),'currency':record['currency'],
               'occurred_at':occurred,'merchant':record.get('merchant','')}
        normalized=normalize_event(event)
        if existing and (existing.amount!=amount or existing.currency!=record['currency'] or existing.event_type!=kind or
                         normalize_event({'event_type':existing.event_type,'amount':str(existing.amount),
                            'currency':existing.currency,'occurred_at':existing.occurred_at})['occurred_at']!=normalized['occurred_at']):
            raise ValueError('TRANSACTION_CONFLICT')
        asset='ASSET:'+str(funding.id)
        if kind=='INTERNAL_TRANSFER':
            other_id=correction.get('counterpart_account_id')
            other=next((a for a in self.accounts(s,identity) if a.id==other_id),None)
            if other is None or other.id==funding.id or other.currency!=funding.currency:raise ValueError('COUNTERPART_ACCOUNT_REQUIRED')
            counterpart='ASSET:'+str(other.id)
            debit,credit=(counterpart,asset) if record['nature']=='支出' else (asset,counterpart)
        elif kind=='CASH_EXPENSE':debit,credit='EXPENSE:UNCLASSIFIED',asset
        elif kind=='REFUND':debit,credit=asset,'EXPENSE:UNCLASSIFIED'
        else:debit,credit=asset,'INCOME:UNCLASSIFIED'
        ledger=GeneralLedger(self.db)
        prior=s.scalar(select(JournalEntry).where(JournalEntry.transaction_id==existing.id).limit(1)) if existing else None
        proof=canonical_json({'record':record,'correction':correction,'funding_account_id':funding.id})
        imported=ledger.ingest(identity['financial_scope'],selection['platform'],
            f"file:{row.source_path_or_hash}:{record['record_key']}",event,reference,reference_verified=True,
            recorded_at=recorded_at,source_payload_hash=digest(json.loads(proof)))
        if imported['status']!='LINKED':raise ValueError('TRANSACTION_CONFLICT')
        try:entry=ledger.post(imported['transaction_id'],debit,credit,confirmed=True,recorded_at=recorded_at)
        except ValueError as exc:
            raise ValueError('UNRESOLVED_PRIOR_EVIDENCE' if 'Unresolved evidence' in str(exc) else 'TRANSACTION_CONFLICT') from exc
        old=s.scalar(select(RawEventEvidence).where(RawEventEvidence.source_evidence_id==source.id,
                                                  RawEventEvidence.record_key==record['record_key']).limit(1))
        if old is None:
            s.add(RawEventEvidence(source_evidence_id=source.id,source_id=source.source_id,
                source_file_sha256=row.source_path_or_hash,record_key=record['record_key'],
                source_locator=canonical_json({'locator':record['locator'],'adapter':source.adapter,'correction':correction}),
                raw_text_hash=hashlib.sha256(record['original_text'].encode()).hexdigest(),original_source_text=record['original_text'],
                original_source_nature=record['nature'],transaction_datetime=occurred,amount=amount,
                currency=record['currency'],account_alias='ACCOUNT:'+str(funding.id),
                source_transaction_type=kind,confidence=Decimal(record['confidence']),
                canonical_transaction_id=imported['transaction_id'],status='AUTO_SYNCED',ingestion_timestamp=recorded_at))
        return entry,bool(prior)

    def _snapshot(self,s,identity,selection,parsed,source,row,recorded_at):
        snapshot=parsed['snapshot'];issues=parsed['issues']
        blocking={'SNAPSHOT_DATE_REQUIRED','SNAPSHOT_DATE_CONFLICT','SNAPSHOT_VALUE_CONFLICT','HOLDING_DUPLICATE_OR_OVERLAP'}
        if any(i['code'] in blocking for i in issues):return None,False
        if not snapshot.get('date') or not (snapshot['fields'] or snapshot['positions']):return None,False
        account=s.get(Account,selection['account_id'])
        if account.currency!='CNY':raise ValueError('FUNDING_ACCOUNT_REQUIRED')
        key='AUTO_SNAPSHOT:'+digest([identity['financial_scope'],account.id,snapshot['date'],snapshot['fields'],snapshot['positions']])
        prior=s.scalar(select(AuditLog).where(AuditLog.action==key).limit(1))
        if prior:return json.loads(prior.payload)['snapshot_id'],True
        fields={k:Decimal(v) for k,v in snapshot['fields'].items()}
        record=Snapshot(account_id=account.id,captured_at=snapshot['date'],created_at=recorded_at,
            source='automatic_import:'+str(source.id),verification_status='OCR_EXTRACTED',
            holdings_complete=False,**fields)
        s.add(record);s.flush()
        for position in snapshot['positions']:
            instrument=s.scalar(select(Instrument).join(PositionSnapshot,PositionSnapshot.instrument_id==Instrument.id)
                .join(Snapshot,Snapshot.id==PositionSnapshot.snapshot_id).where(Snapshot.account_id==account.id,
                    Instrument.name==position['name']).order_by(Instrument.id).limit(1))
            if instrument is None:
                instrument=Instrument(name=position['name'],type='未分类');s.add(instrument);s.flush()
            s.add(PositionSnapshot(snapshot_id=record.id,instrument_id=instrument.id,
                confidence='0.9',**{k:Decimal(v) for k,v in position.items() if k!='name'}))
        s.add(AuditLog(action=key,payload=canonical_json({'snapshot_id':record.id,'item_id':row.id,
            'source_evidence_id':source.id,'actor':identity['user_id'],'quality':'OCR_EXTRACTED',
            'is_financial_truth':False,'holdings_complete':False}),created_at=recorded_at))
        return record.id,False

    def process_one(self,item_id):
        claimed=self._claim(item_id)
        if not claimed:return False
        job,path,mime,file_hash=claimed;identity=job['identity'];selection=job['selection']
        try:
            parsed=self.parser(path,mime,selection['platform'],self.db.storage_root,
                               effective_date=selection['effective_date'])
            if len(json.dumps(parsed,ensure_ascii=False))>6*1024*1024:raise ExtractionError('DOCUMENT_TOO_COMPLEX')
            if file_sha256(path)!=file_hash:raise ExtractionError('SOURCE_CHANGED')
            with confirmed_transaction(self.db) as phase:
                phase_row=phase.scalar(select(ImportRecord).where(ImportRecord.id==item_id).with_for_update())
                phase_meta=json.loads(phase_row.raw_json);phase_job=phase_meta.get(JOB,{})
                if phase_job.get('token')!=job['token']:return False
                phase_job.update(state='SYNCING',updated_at=now());phase_meta[JOB]=phase_job
                phase_row.raw_json=json.dumps(phase_meta,ensure_ascii=False,sort_keys=True)
            with confirmed_transaction(self.db) as s:
                ClientFirstMemberService.binding(s,identity,lock=True)
                row=s.scalar(self.inbox.query(identity['financial_scope']).where(ImportRecord.id==item_id).with_for_update())
                if row is None:raise LookupError('receipt unavailable')
                meta=json.loads(row.raw_json);active=meta.get(JOB,{})
                if active.get('token')!=job['token']:return False
                self.inbox.path(row)
                target=s.scalar(ClientAccountsService.query(identity['financial_scope']).where(Account.id==selection['account_id'],Account.active.is_(True)).limit(1))
                if target is None or ClientAccountsService.item(target,identity['financial_scope'])['metadata_fingerprint']!=selection['account_fingerprint']:
                    raise ExtractionError('ACCOUNT_CHANGED')
                recorded_at=now();issues=list(parsed['issues']);entries=[];snapshots=[];duplicates=0
                source=s.scalar(select(StatementSourceEvidence).where(StatementSourceEvidence.scope==identity['financial_scope'],
                    StatementSourceEvidence.source_file_sha256==file_hash).limit(1))
                if source and (source.source_id!=f'AUTO_INBOX:{row.id}' or source.account_alias!='ACCOUNT:'+str(target.id)):
                    raise ExtractionError('SOURCE_ALREADY_IMPORTED_REVIEW')
                if source is None:
                    source=StatementSourceEvidence(scope=identity['financial_scope'],source_id=f'AUTO_INBOX:{row.id}',
                        original_filename=meta['filename'],provider=selection['platform'],source_type=parsed['kind'],
                        account_alias='ACCOUNT:'+str(target.id),source_file_sha256=file_hash,adapter=parsed['adapter'],
                        adapter_version=VERSION,page_count=parsed['page_count'],parsing_confidence=Decimal('0.95'),
                        status='AUTO_PARSED',ingestion_timestamp=recorded_at)
                    s.add(source);s.flush()
                for record in parsed['records']:
                    try:
                        with s.begin_nested():
                            entry,duplicate=self._transaction(s,identity,selection,record,source,row,recorded_at)
                            entries.append(entry);duplicates+=int(duplicate)
                    except (ValueError,IntegrityError) as exc:
                        code=str(exc) if str(exc) in MESSAGES else 'TRANSACTION_CONFLICT'
                        issues.append({'code':code,'locator':record['record_key']})
                if parsed.get('snapshot'):
                    snapshot,duplicate=self._snapshot(s,identity,selection,parsed,source,row,recorded_at)
                    if snapshot:snapshots.append(snapshot);duplicates+=int(duplicate)
                result={'synced_count':len(entries)+len(snapshots)-duplicates,'duplicate_count':duplicates,
                    'review_count':len(issues),'skipped_count':parsed['skipped_count'],'source_evidence_id':source.id,
                    'omitted_field_count':len((parsed.get('snapshot') or {}).get('omitted_fields',[])),
                    'ledger_entry_ids':entries,'snapshot_ids':snapshots,'record_count':len(parsed['records']),
                    'snapshot_quality':'OCR_EXTRACTED' if snapshots else None,
                    'authoritative_snapshot_created':False}
                active.update(state='NEEDS_ATTENTION' if issues else 'SYNCED',updated_at=now(),lease_until=None,
                              parsed=parsed,result=result,issues=issues)
                meta[JOB]=active;row.raw_json=json.dumps(meta,ensure_ascii=False,sort_keys=True)
                s.add(AuditLog(action='PLATFORM_IMPORT_COMPLETED',payload=canonical_json({'item_id':row.id,
                    'file_sha256':file_hash,'actor':identity['user_id'],'attempt':job['attempt'],'result':result}),created_at=recorded_at))
        except Exception as exc:
            code=str(exc) if isinstance(exc,(ValueError,ExtractionError)) and str(exc) in MESSAGES else 'LOCAL_RECOGNITION_FAILED'
            with confirmed_transaction(self.db) as s:
                row=s.get(ImportRecord,item_id)
                if row:
                    meta=json.loads(row.raw_json);active=meta.get(JOB,{})
                    if active.get('token')==job['token']:
                        active.update(state='FAILED',updated_at=now(),lease_until=None,issues=[{'code':code,'locator':'file'}])
                        meta[JOB]=active;row.raw_json=json.dumps(meta,ensure_ascii=False,sort_keys=True)
        return True

    def _run(self):
        cursor=0
        while not self.stop.is_set():
            try:
                with self.db.session() as s:
                    rows=s.execute(select(ImportRecord.id,ImportRecord.raw_json).where(
                        ImportRecord.source_type=='s05_inbox',ImportRecord.id>cursor).order_by(ImportRecord.id).limit(100)).all()
                for ident,raw in rows:
                    if self.stop.is_set():return
                    job=json.loads(raw).get(JOB,{})
                    if job.get('state') in ACTIVE:self.process_one(ident)
                    cursor=ident
                if len(rows)==100:continue
                cursor=0;self.wake.wait(2);self.wake.clear()
            except Exception:
                # No source/error text is logged. Retain the durable queue and
                # retry the bounded scan; processing leases expire after restart.
                cursor=0;self.stop.wait(2)

    def start(self):
        if self.worker is not None:raise RuntimeError('import worker already started')
        self.worker=threading.Thread(target=self._run,name='pwos-local-import-worker',daemon=True);self.worker.start()

    def close(self):
        self.stop.set();self.wake.set()
        if self.worker:self.worker.join(timeout=5)
