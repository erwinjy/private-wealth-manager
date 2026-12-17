"""Source-only, conservative adapters for the platform-confirmed import flow.

No model-generated money, inferred dates, account creation or financial writes.
One file may produce good rows and separate exceptions. Every returned amount
is a Decimal string and every transaction identity comes from source evidence.
"""
import csv
from datetime import date,datetime
from decimal import Decimal,InvalidOperation
import hashlib,io,re
from pathlib import Path

from src.importers.statement_adapters import (
    AlipayCertificateAdapter,BocomStatementAdapter,CmbDebitStatementAdapter,
    CmbCreditCardStatementAdapter,UnsupportedStatementLayout,
)
from src.recognition.ocr import TextBlock
from src.recognition.parser import parse_blocks
from src.recognition.offline_import import extract_local,ExtractionError

VERSION='platform-import-1'
PLATFORMS={'ALIPAY':'支付宝 / 蚂蚁财富','WECHAT':'微信支付','BOCOM':'交通银行',
           'CMB_DEBIT':'招商银行储蓄卡','CMB_CREDIT':'招商银行信用卡','BOC':'中国银行'}

def platform_code(value):
    text=str(value).strip().lower()
    if text in PLATFORMS:return text
    for code in PLATFORMS:
        if text==code.lower():return code
    if any(s in text for s in ('支付宝','蚂蚁','余额宝','alipay')):return 'ALIPAY'
    if any(s in text for s in ('微信','零钱','财付通','wechat','weixin')):return 'WECHAT'
    if any(s in text for s in ('交通银行','bocom')):return 'BOCOM'
    if any(s in text for s in ('招商','cmb')):return 'CMB_CREDIT' if '信用' in text or 'credit' in text else 'CMB_DEBIT'
    if text in ('中国银行','boc'):return 'BOC'
    return 'OTHER:'+hashlib.sha256(text.encode()).hexdigest()[:20]

def money(value):
    if isinstance(value,bool):raise ValueError('AMOUNT_UNCLEAR')
    text=str(value).strip().replace(',','').replace('￥','').replace('¥','').replace('元','')
    if not re.fullmatch(r'[+-]?\d+(?:\.\d{1,4})?',text):raise ValueError('AMOUNT_UNCLEAR')
    result=Decimal(text)
    if not result.is_finite():raise ValueError('AMOUNT_UNCLEAR')
    return format(result,'f')

def instant(value):
    text=str(value).strip().replace('/','-').replace('年','-').replace('月','-').replace('日',' ')
    text=re.sub(r'\s+',' ',text)
    try:
        parsed=datetime.fromisoformat(text)
        if not re.search(r'\d{1,2}:\d{2}',text):raise ValueError()
        # These provider exports explicitly use China local time. No file
        # receive time is substituted for a missing transaction timestamp.
        return parsed.isoformat() if parsed.tzinfo else parsed.isoformat()+'+08:00'
    except ValueError as exc:raise ValueError('DATE_UNCLEAR') from exc

def issue(code,locator='file'):
    return {'code':code,'locator':locator}

def classify(nature,description,status):
    joined=description+' '+status
    if any(s in joined for s in ('转账','还款','充值','提现','余额宝','理财','申购','赎回','基金','借款','红包','亲属卡','代付')):
        return 'UNCLASSIFIED'
    if '退款' in joined:return 'REFUND' if nature=='收入' else 'UNCLASSIFIED'
    if nature=='支出':return 'CASH_EXPENSE'
    if nature=='收入':
        if any(s in joined for s in ('工资','薪资','劳务','商家收款','经营收入','利息','收益发放')):
            return 'DIVIDEND' if '收益发放' in joined else 'INCOME'
    return 'UNCLASSIFIED'

ALIASES={
 'time':('交易时间','交易创建时间','付款时间','支付时间','交易日期时间'),
 'nature':('收/支','收支','收支类型','收/支/其他'),
 'amount':('金额','金额(元)','金额（元）','交易金额','交易金额(元)'),
 'order':('交易订单号','交易号','交易单号','订单号'),
 'merchant':('交易对方','对方名称','商户名称'),
 'description':('商品说明','商品名称','商品','交易类型','摘要'),
 'payment':('收/付款方式','付款方式','支付方式','收付款方式'),
 'status':('交易状态','当前状态','状态'),
 'currency':('币种','货币','交易币种','currency','Currency'),
}

def currency(value):
    text=str(value).strip().upper()
    aliases={'人民币':'CNY','元':'CNY','美元':'USD','港币':'HKD','港元':'HKD','欧元':'EUR'}
    code=aliases.get(text,text)
    if code not in ('CNY','USD','HKD','EUR','GBP','JPY','AUD','CAD','SGD','CHF'):
        raise ValueError('CURRENCY_UNCLEAR')
    return code

def mismatch(text,platform):
    alipay=any(word in text for word in ('支付宝','蚂蚁财富'))
    wechat=any(word in text for word in ('微信支付','财付通'))
    return (alipay and not wechat and platform=='WECHAT') or (wechat and not alipay and platform=='ALIPAY')

def clean_header(value):return re.sub(r'\s+','',str(value)).strip('\ufeff\t')

def parse_tables(sheets,platform,effective_date=None):
    result={'kind':'TRANSACTIONS','adapter':'PLATFORM_TABLE','version':VERSION,'records':[],
            'issues':[],'skipped_count':0,'snapshot':None,'page_count':len(sheets)}
    found=False;total_rows=0
    for sheet_index,sheet in enumerate(sheets,1):
        rows=sheet['rows'];header=None;columns={}
        for index,row in enumerate(rows[:100]):
            names=[clean_header(v) for v in row]
            candidate={}
            for key,aliases in ALIASES.items():
                matches=[i for i,n in enumerate(names) if n in aliases]
                if len(matches)>1 and key not in ('description',):
                    candidate={};break
                if matches:candidate[key]=matches[0]
            if {'time','nature','amount','order'}<=candidate.keys():
                header=index;columns=candidate;break
        if header is None:
            # A nonempty second sheet is not silently omitted from an import.
            if any(any(str(v).strip() for v in row) for row in rows):
                result['issues'].append(issue('UNSUPPORTED_TABLE_LAYOUT',f'sheet:{sheet_index}'))
            continue
        metadata='\n'.join('\t'.join(map(str,r)) for r in rows[:header])
        if mismatch(metadata,platform):
            result['issues'].append(issue('PLATFORM_MISMATCH',f'sheet:{sheet_index}'));continue
        found=True
        for index,row in enumerate(rows[header+1:],header+2):
            if not any(str(v).strip() for v in row):continue
            first=str(row[0]).strip() if row else ''
            if first.startswith(('----','合计','共计','导出时间','说明：','注：')) and not re.search(r'20\d{2}[-/年]',first):continue
            total_rows+=1
            if total_rows>5000:raise ExtractionError('DOCUMENT_TOO_COMPLEX')
            locator=f'sheet:{sheet_index}:row:{index}'
            def cell(key):
                at=columns.get(key)
                return str(row[at]).strip().strip('\t') if at is not None and at<len(row) else ''
            status=cell('status')
            if status in ('交易关闭','已关闭','支付失败','已取消','已撤销'):
                result['skipped_count']+=1;continue
            try:
                amount=money(cell('amount'));nature=cell('nature')
                if nature not in ('收入','支出','不计收支','不计收入支出','/','其他'):
                    raise ValueError('DIRECTION_UNCLEAR')
                if Decimal(amount)<0:raise ValueError('AMOUNT_DIRECTION_CONFLICT')
                if Decimal(amount)==0:
                    result['skipped_count']+=1;continue
                occurred=instant(cell('time'));order=cell('order')
                if not re.fullmatch('[A-Za-z0-9_-]{8,80}',order):raise ValueError('TRANSACTION_ID_UNCLEAR')
                merchant=cell('merchant')[:160];description=cell('description')[:1000]
                event=classify(nature,description+' '+merchant,status)
                error=None
                if status not in ('交易成功','支付成功','已收款','已转账','收款成功','转账成功','退款成功'):
                    error='TRANSACTION_STATUS_UNCLEAR'
                elif event=='UNCLASSIFIED':error='TRANSACTION_PURPOSE_UNCLEAR'
                unit=currency(cell('currency')) if 'currency' in columns else 'CNY'
                record={'record_key':locator,'occurred_at':occurred,'external_id':order,'amount':amount,
                    'currency':unit,'nature':nature,'event_type':event,'merchant':merchant or description[:160],
                    'payment_method':cell('payment'),'original_text':'\t'.join(map(str,row)),
                    'confidence':'1','issue_code':error,'locator':locator}
                result['records'].append(record)
            except (ValueError,InvalidOperation) as exc:
                code=str(exc) if str(exc) in ('DATE_UNCLEAR','AMOUNT_UNCLEAR','DIRECTION_UNCLEAR',
                    'AMOUNT_DIRECTION_CONFLICT','TRANSACTION_ID_UNCLEAR','CURRENCY_UNCLEAR') else 'ROW_UNCLEAR'
                result['issues'].append(issue(code,locator))
    if not found:
        assets=asset_tables(sheets,platform,effective_date)
        if assets:return assets
    if not found and not result['issues']:result['issues'].append(issue('UNSUPPORTED_TABLE_LAYOUT'))
    if found and not result['records'] and not result['issues'] and not result['skipped_count']:
        result['issues'].append(issue('NO_FINANCIAL_DATA'))
    return result

def asset_tables(sheets,platform,effective_date):
    # Only explicitly labelled asset values and holdings are imported. Never
    # sum unrelated worksheets or infer a total from a partial holdings list.
    pages=[];positions=[];issues=[];recognized=False
    label_map={'总资产':'total_asset','资产总额':'total_asset','现金余额':'cash','可用余额':'cash',
               '累计收益':'cumulative_pnl','总收益':'cumulative_pnl','今日收益':'daily_pnl'}
    for si,sheet in enumerate(sheets,1):
        blocks=[];rows=sheet['rows'];header=None
        metadata='\n'.join('\t'.join(map(str,r)) for r in rows[:100])
        if mismatch(metadata,platform):return None
        for ri,row in enumerate(rows[:100]):
            names=[clean_header(v) for v in row]
            if '产品名称' in names and any(v in names for v in ('持有金额','持有市值','市值')):
                header=(ri,names);recognized=True;break
        upto=header[0] if header else len(rows)
        for ri,row in enumerate(rows[:upto]):
            if not any(str(v).strip() for v in row):continue
            if len(row)>=2 and clean_header(row[0]) in label_map:
                recognized=True
                try:value=money(row[1])
                except ValueError:issues.append(issue('AMOUNT_UNCLEAR',f'sheet:{si}:row:{ri+1}'));continue
                blocks.extend([{'text':clean_header(row[0]),'bbox':[10,ri*100,200,ri*100+20],'confidence':1},
                    {'text':value,'bbox':[450,ri*100,650,ri*100+20],'confidence':1}])
            elif clean_header(row[0]) in ('资料日期','资产日期','持仓日期','日期') and len(row)>=2:
                blocks.append({'text':str(row[1]),'bbox':[10,ri*100,650,ri*100+20],'confidence':1})
            elif clean_header(row[0])=='币种' and len(row)>=2 and str(row[1]).strip() not in ('CNY','人民币','元'):
                issues.append(issue('CURRENCY_UNCLEAR',f'sheet:{si}'))
        if header:
            hi,names=header;name_col=names.index('产品名称')
            value_cols=[i for i,n in enumerate(names) if n in ('持有金额','持有市值','市值')]
            if len(value_cols)!=1:return None
            for ri,row in enumerate(rows[hi+1:],hi+2):
                if not any(str(v).strip() for v in row):continue
                try:
                    name=str(row[name_col]).strip();value=money(row[value_cols[0]])
                    if not name or name.startswith(('合计','总计')):continue
                    if Decimal(value)<0:raise ValueError()
                    if '币种' in names and currency(row[names.index('币种')])!='CNY':raise ValueError()
                    positions.append({'name':name,'market_value':value})
                except (ValueError,IndexError):issues.append(issue('HOLDING_UNCLEAR',f'sheet:{si}:row:{ri}'))
        elif not blocks:
            issues.append(issue('UNSUPPORTED_TABLE_LAYOUT',f'sheet:{si}'))
        pages.append({'text':'\n'.join(b['text'] for b in blocks),'blocks':blocks,'ocr':False})
    if not recognized:return None
    result=visual_snapshot(pages,effective_date)
    if result is None:
        days=set()
        for p in pages:
            for b in p['blocks']:
                try:days.add(date.fromisoformat(b['text'][:10]).isoformat())
                except ValueError:pass
        day=effective_date or (next(iter(days)) if len(days)==1 else None)
        result={'kind':'SNAPSHOT','adapter':'PLATFORM_ASSET_TABLE','version':VERSION,'records':[],
            'skipped_count':0,'page_count':len(sheets),'issues':[],'snapshot':{'date':day,'fields':{},
            'positions':[],'quality':'OCR_EXTRACTED','holdings_complete':False,'date_source':'USER_EXCEPTION' if effective_date else 'SOURCE'}}
        if not day:result['issues'].append(issue('SNAPSHOT_DATE_REQUIRED'))
    result['adapter']='PLATFORM_ASSET_TABLE';result['snapshot']['positions']=positions
    if len({p['name'] for p in positions})!=len(positions):issues.append(issue('HOLDING_DUPLICATE_OR_OVERLAP'))
    result['issues'].extend(issues)
    if any(i['code']=='CURRENCY_UNCLEAR' for i in issues):
        result['snapshot']['fields']={};result['snapshot']['positions']=[]
    return result

def csv_sheets(path):
    raw=Path(path).read_bytes()
    for encoding in ('utf-8-sig','gb18030'):
        try:text=raw.decode(encoding);break
        except UnicodeError:pass
    else:raise ExtractionError('UNSUPPORTED_FILE_CONTENT')
    if '\x00' in text:raise ExtractionError('UNSUPPORTED_FILE_CONTENT')
    rows=[]
    try:
        for row in csv.reader(io.StringIO(text)):
            if len(rows)>20100 or len(row)>80 or any(len(v)>20000 for v in row):
                raise ExtractionError('DOCUMENT_TOO_COMPLEX')
            rows.append(row)
    except csv.Error as exc:raise ExtractionError('UNSUPPORTED_FILE_CONTENT') from exc
    return [{'name':'CSV','rows':rows}]

def confidence_for(blocks,text):
    values=[Decimal(str(b['confidence'])) for b in blocks if text in b['text']]
    return min(values) if values else Decimal('0')

def visual_snapshot(pages,effective_date=None):
    blocks=[TextBlock(b['text'],b['bbox'],b['confidence']) for p in pages for b in p['blocks']]
    if not blocks:return None
    # Independent pages are never flattened into one geometry for amount matching.
    parsed_pages=[parse_blocks([TextBlock(b['text'],b['bbox'],b['confidence']) for b in p['blocks']]) for p in pages]
    fields={};positions=[];issues=[];omitted=[]
    for parsed in parsed_pages:
        for key,value in parsed['fields'].items():
            if key in fields and fields[key]['value']!=value['value']:
                issues.append(issue('SNAPSHOT_VALUE_CONFLICT'));continue
            fields[key]=value
        positions.extend(parsed['positions'])
    if not fields and not positions:return None
    days=set()
    for block in blocks:
        for match in re.finditer(r'(20\d{2})[-年/.](\d{1,2})[-月/.](\d{1,2})日?',block.text):
            try:days.add(date(*map(int,match.groups())).isoformat())
            except ValueError:continue
    day=next(iter(days)) if len(days)==1 else None
    if effective_date:
        if day and day!=effective_date:issues.append(issue('SNAPSHOT_DATE_CONFLICT'))
        else:day=effective_date
    if not day:issues.append(issue('SNAPSHOT_DATE_REQUIRED'))
    selected={}
    for key,value in fields.items():
        if Decimal(str(value['confidence']))<Decimal('0.9'):
            if key in ('total_asset','cash'):issues.append(issue('AMOUNT_UNCLEAR',key))
            else:omitted.append({'field':key,'locator':key,'reason':'LOW_CONFIDENCE'})
            continue
        amount=money(value['value'])
        if key in ('total_asset','cash') and Decimal(amount)<0:
            issues.append(issue('AMOUNT_UNCLEAR',key));continue
        selected[key]=amount
    # "Yesterday's earnings" is never silently attributed to today's date.
    if 'daily_pnl' in selected and any('昨日收益' in b.text for b in blocks):
        selected.pop('daily_pnl');omitted.append({'field':'daily_pnl','locator':'daily_pnl','reason':'DIFFERENT_EFFECTIVE_DATE'})
    if 'total_asset' in selected and 'cash' in selected and Decimal(selected['cash'])>Decimal(selected['total_asset']):
        issues.append(issue('SNAPSHOT_VALUE_CONFLICT'))
    holdings=[]
    for index,position in enumerate(positions):
        if 'market_value' not in position:continue
        if any(Decimal(str(position[k]['confidence']))<Decimal('0.9') for k in ('name','market_value')):
            issues.append(issue('HOLDING_UNCLEAR',f'holding:{index+1}'));continue
        holding={'name':position['name']['value']}
        for key,value in position.items():
            if key not in ('market_value','quantity','daily_pnl','holding_pnl','return_pct'):continue
            if Decimal(str(value['confidence']))<Decimal('0.9'):
                omitted.append({'field':key,'locator':f'holding:{index+1}:{key}','reason':'LOW_CONFIDENCE'})
                continue
            holding[key]=money(value['value'])
        holdings.append(holding)
    names=[p['name'] for p in holdings]
    if len(set(names))!=len(names):issues.append(issue('HOLDING_DUPLICATE_OR_OVERLAP'))
    if not selected and not holdings:issues.append(issue('NO_FINANCIAL_DATA'))
    return {'kind':'SNAPSHOT','adapter':'LOCAL_OCR_ASSET_SCREENSHOT','version':VERSION,
        'records':[],'skipped_count':0,'page_count':len(pages),'issues':issues,
        'snapshot':{'date':day,'fields':selected,'positions':holdings,'holdings_complete':False,
                    'quality':'OCR_EXTRACTED','date_source':'USER_EXCEPTION' if effective_date else 'SOURCE',
                    'omitted_fields':omitted,
                    'local_recognition_checks':[{'page':page_index,'bbox':b['bbox'],
                        'first_pass_confidence':b['first_pass_confidence'],
                        'verified_confidence':b['confidence'],'method':'MATCHING_LOCAL_CROP'}
                        for page_index,p in enumerate(pages,1) for b in p['blocks']
                        if b.get('local_crop_verification',{}).get('agreement') is True]}}

def parse_pdf_pages(pages,platform,alias):
    texts=tuple(p['text'] for p in pages)
    adapters={'ALIPAY':AlipayCertificateAdapter,'BOCOM':BocomStatementAdapter,
              'CMB_DEBIT':CmbDebitStatementAdapter,'CMB_CREDIT':CmbCreditCardStatementAdapter}
    if platform not in adapters:return None
    try:parsed=adapters[platform]().parse(texts,alias)
    except (UnsupportedStatementLayout,ValueError):return None
    records=[]
    scanned=any(p['ocr'] for p in pages)
    for item in parsed.records:
        order=None
        if platform=='ALIPAY':
            match=re.fullmatch(r'trade:(\d{16,}):.*',item.canonical_key)
            if match:order=match.group(1)
        nature={'CREDIT':'收入','DEBIT':'支出'}.get(item.original_source_nature,item.original_source_nature)
        event=item.event_type
        if platform=='ALIPAY':event=classify(nature,item.source_transaction_type,'交易成功')
        # An OCR reconstruction of a PDF table cannot independently verify
        # every character/order; retain it for review, never auto-post it.
        error='SCANNED_TABLE_REQUIRES_CHECK' if scanned else None
        if not order:error=error or 'TRANSACTION_ID_UNCLEAR'
        if event=='UNCLASSIFIED':error=error or 'TRANSACTION_PURPOSE_UNCLEAR'
        method=''
        for word in ('账户余额','支付宝余额','余额宝','银行卡','零钱','信用卡'):
            if word in item.original_source_text:method=word;break
        records.append({'record_key':item.record_key,'occurred_at':item.transaction_datetime,
            'external_id':order,'amount':format(item.amount,'f'),'currency':item.currency,
            'nature':nature,'event_type':event,'merchant':item.merchant,'payment_method':method,
            'original_text':item.original_source_text,'confidence':format(item.confidence,'f'),
            'issue_code':error,'locator':f'page:{item.page}:item:{item.item_index}'})
    return {'kind':'TRANSACTIONS','adapter':parsed.adapter,'version':VERSION,'records':records,
            'issues':[],'skipped_count':0,'snapshot':None,'page_count':len(pages)}

def visual_transaction(pages,platform):
    if len(pages)!=1:return None
    blocks=pages[0]['blocks'];text='\n'.join(b['text'] for b in blocks)
    if not any(s in text for s in ('支付成功','交易成功','收款成功','退款成功')):return None
    values={};scores=[]
    labels={'amount':('支付金额','付款金额','交易金额','收款金额','退款金额'),
            'occurred_at':('交易时间','支付时间','付款时间','收款时间'),
            'external_id':('交易单号','交易订单号','订单号','交易号'),
            'payment_method':('付款方式','支付方式')}
    for key,words in labels.items():
        candidates=[]
        for i,block in enumerate(blocks):
            for label in words:
                if block['text'].startswith(label):
                    value=block['text'][len(label):].strip(' :：')
                    score=block['confidence']
                    if not value:
                        x1,y1,x2,y2=block['bbox'];height=max(12,y2-y1)
                        near=[b for j,b in enumerate(blocks) if j!=i and b['bbox'][0]>=x2-3
                              and abs((b['bbox'][1]+b['bbox'][3]-y1-y2)/2)<height*.7]
                        if len(near)==1:value=near[0]['text'];score=min(score,near[0]['confidence'])
                    if value:candidates.append((value,score))
        if len(candidates)==1:values[key]=candidates[0][0];scores.append(candidates[0][1])
    if not {'amount','occurred_at','external_id'}<=values.keys():return None
    try:
        values['amount']=money(values['amount']);values['occurred_at']=instant(values['occurred_at'])
        if not re.fullmatch('[A-Za-z0-9_-]{8,80}',values['external_id']):return None
        if Decimal(values['amount'])<=0:return None
    except ValueError:return None
    nature='收入' if any(s in text for s in ('收款成功','退款成功')) else '支出'
    event=classify(nature,text,'退款成功' if '退款成功' in text else '交易成功')
    error=None
    if min(scores)<.98:error='AMOUNT_OR_TRANSACTION_ID_UNCLEAR'
    if event=='UNCLASSIFIED':error=error or 'TRANSACTION_PURPOSE_UNCLEAR'
    return {'kind':'TRANSACTIONS','adapter':'LOCAL_OCR_PAYMENT_DETAIL','version':VERSION,'page_count':1,
        'records':[{'record_key':'image:1','locator':'image:1','currency':'CNY','nature':nature,
            'event_type':event,'merchant':'','original_text':text,'confidence':str(min(scores)),
            'payment_method':values.get('payment_method',''),'issue_code':error,**values}],
        'issues':[],'skipped_count':0,'snapshot':None}

def parse_source(path,mime,platform,storage_root,*,effective_date=None,extractor=None):
    if mime=='text/csv':return parse_tables(csv_sheets(path),platform,effective_date)
    extracted=(extractor or extract_local)(path,mime,storage_root)
    if extracted['kind']=='TABLE':return parse_tables(extracted['sheets'],platform,effective_date)
    pages=extracted['pages']
    text='\n'.join(p['text'] for p in pages)
    if re.search(r'美元|港元|港币|欧元|英镑|日元|\b(?:USD|HKD|EUR|GBP|JPY|AUD|CAD|SGD|CHF)\b',text,re.I):
        return {'kind':'EMPTY','adapter':'CURRENCY_CHECK','version':VERSION,'page_count':len(pages),
                'records':[],'snapshot':None,'skipped_count':0,'issues':[issue('CURRENCY_UNCLEAR')]}
    detected='ALIPAY' if '支付宝' in text or '蚂蚁财富' in text else 'WECHAT' if '微信支付' in text or '财付通' in text else None
    if detected and platform in ('ALIPAY','WECHAT') and detected!=platform:
        return {'kind':'EMPTY','adapter':'PLATFORM_CHECK','version':VERSION,'page_count':len(pages),
                'records':[],'snapshot':None,'skipped_count':0,'issues':[issue('PLATFORM_MISMATCH')]}
    if extracted['kind']=='PDF':
        result=parse_pdf_pages(pages,platform,'')
        if result:return result
    result=visual_transaction(pages,platform) or visual_snapshot(pages,effective_date)
    if result:return result
    return {'kind':'EMPTY','adapter':'LOCAL_RECOGNITION','version':VERSION,'page_count':len(pages),
        'records':[],'snapshot':None,'skipped_count':0,'issues':[issue('NO_FINANCIAL_DATA' if extracted['kind']=='IMAGE' else 'UNSUPPORTED_PDF_LAYOUT')]}
