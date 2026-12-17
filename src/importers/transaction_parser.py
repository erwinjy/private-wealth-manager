"""Deterministic parsers for normalized payment notifications, card mail and bills."""
from __future__ import annotations
import csv
import hashlib
import io
import re
from datetime import datetime, timezone, timedelta
from decimal import Decimal

CURRENCIES={'¥':'CNY','￥':'CNY','CNY':'CNY','RMB':'CNY','$':'USD','USD':'USD','HKD':'HKD'}


def _amount(text):
    match=re.search(r'金额\s*[:：]?\s*(CNY|RMB|USD|HKD|[¥￥$])?\s*(-?\d[\d,]*(?:\.\d{1,2})?)\s*(?:元)?',text,re.I)
    if not match:match=re.search(r'(CNY|RMB|USD|HKD|[¥￥$])\s*(-?\d[\d,]*(?:\.\d{1,2})?)\s*(?:元)?',text,re.I)
    if not match:match=re.search(r'(?:消费|支出|退款|还款|转账|申购|收入)[^\d]{0,8}()(\d[\d,]*(?:\.\d{1,2}|元))',text,re.I)
    if not match:raise ValueError('未识别金额')
    value=Decimal(match.group(2).replace(',','').removesuffix('元'))
    if value<=0:raise ValueError('金额必须大于零')
    return str(value),CURRENCIES.get((match.group(1) or 'CNY').upper(),'CNY')


def _event_type(text):
    if re.search(r'退款|退货',text):return 'CARD_REFUND' if re.search(r'信用卡|贷记卡',text) else 'CASH_REFUND'
    if re.search(r'信用卡还款|还款成功|还入',text):return 'CARD_REPAYMENT'
    if re.search(r'基金申购|买入基金|定投',text):return 'FUND_PURCHASE'
    if re.search(r'转账|转出|转入',text):return 'TRANSFER'
    if re.search(r'工资|薪资|收入到账',text):return 'INCOME'
    if re.search(r'分红',text):return 'DIVIDEND'
    if re.search(r'利息支出',text):return 'INTEREST'
    return 'CARD_EXPENSE' if re.search(r'信用卡|贷记卡|尾号\d{4}',text) else 'CASH_EXPENSE'


def _timestamp(text, received_at):
    patterns=(r'(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})日?[ T](\d{1,2}):?(\d{2})',
              r'(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})日?')
    for pattern in patterns:
        match=re.search(pattern,text)
        if match:
            parts=[int(v) for v in match.groups()]
            while len(parts)<5:parts.append(0)
            # Payment sources are configured for China local time; persist an aware offset.
            return datetime(*parts,tzinfo=timezone(timedelta(hours=8))).isoformat()
    value=datetime.fromisoformat(received_at)
    if value.tzinfo is None:raise ValueError('接收时间必须包含时区')
    return value.isoformat()


def _merchant(text):
    for pattern in (r'(?:商户|交易对象|收款方)[:：]\s*([^\n，,]{1,80})',r'在([^\n，,]{1,40})消费'):
        match=re.search(pattern,text)
        if match:return re.sub(r'\s+',' ',match.group(1)).strip()
    return '待分类商户'


def parse_message(provider, message_id, text, received_at):
    """Return a whitelisted event plus explicit or review-only correlation identity."""
    if provider not in {'ALIPAY_NOTIFICATION','WECHAT_NOTIFICATION','BANK_NOTIFICATION','CARD_EMAIL','OFFICIAL_BILL'}:
        raise ValueError('不支持的数据来源')
    if not message_id or not isinstance(text,str) or len(text)>100_000:raise ValueError('消息无效或过长')
    amount,currency=_amount(text);occurred=_timestamp(text,received_at);merchant=_merchant(text)
    event=dict(event_type=_event_type(text),amount=amount,currency=currency,occurred_at=occurred,merchant=merchant)
    explicit=None
    for pattern in (r'(?:支付宝交易号|微信支付订单号|商户订单号|交易流水号|订单号)[:：\s]*([A-Za-z0-9_-]{6,64})',):
        match=re.search(pattern,text,re.I)
        if match:
            namespace='alipay' if 'ALIPAY' in provider or '支付宝' in text else 'wechat' if 'WECHAT' in provider or '微信' in text else 'payment'
            explicit=f'{namespace}:{match.group(1)}';break
    minute=occurred[:16]
    correlation='correlation:'+hashlib.sha256(f'{event["event_type"]}|{amount}|{currency}|{minute}|{merchant.casefold()}'.encode()).hexdigest()
    # A similarity fingerprint is only a reversible match suggestion. Without a
    # provider-issued business identifier, each source message retains its own
    # canonical event identity so two genuine same-minute purchases cannot vanish.
    source_identity=f'source:{provider}:{message_id}'
    return dict(provider=provider,message_id=message_id,event=event,
                shared_reference=explicit or source_identity,
                correlation_candidate=None if explicit else correlation,
                reference_verified=bool(explicit),raw_retained=False)


def parse_official_bill(provider, content):
    """Parse exported CSV text. Caller maps/approves rows before posting."""
    if provider not in {'ALIPAY','WECHAT'}:raise ValueError('仅支持支付宝或微信正式账单')
    reader=csv.DictReader(io.StringIO(content.lstrip('\ufeff')))
    aliases={'time':('交易时间','时间'),'amount':('金额','金额(元)'),'merchant':('交易对方','商户','商品说明'),
             'status':('交易状态','当前状态'),'order':('交易订单号','商户单号','订单号'),
             'direction':('收/支','收支'),'trade_type':('交易类型','业务类型'),
             'payment':('支付方式','付款方式','资金渠道')}
    def pick(row,key,required=False):
        value=next((row.get(name,'').strip() for name in aliases[key] if row.get(name,'').strip()),'')
        if required and not value:raise ValueError('账单缺少'+key)
        return value
    rows=[]
    for index,row in enumerate(reader,2):
        status=pick(row,'status')
        if any(word in status for word in ('关闭','失败','取消')):continue
        when=pick(row,'time',True);value=pick(row,'amount',True).replace('¥','').replace('￥','').replace(',','')
        direction=pick(row,'direction');trade_type=pick(row,'trade_type');payment=pick(row,'payment')
        merchant=pick(row,'merchant') or '待分类商户';order=pick(row,'order',True)
        semantics=' '.join((status,direction,trade_type,payment))
        uses_card=bool(re.search(r'信用卡|贷记卡',payment))
        if '退款' in semantics:
            kind='CARD_REFUND' if uses_card else 'CASH_REFUND'
        elif '不计收支' in direction or re.search(r'转账|转入|转出',trade_type):
            kind='TRANSFER'
        elif '收入' in direction:
            kind='INCOME'
        elif uses_card:
            kind='CARD_EXPENSE'
        elif '支出' in direction:
            kind='CASH_EXPENSE'
        else:
            kind='UNKNOWN'
        event=dict(event_type=kind,amount=str(abs(Decimal(value))),currency='CNY',occurred_at=_timestamp(when,when+'+08:00' if 'T' in when else datetime.now(timezone.utc).isoformat()),merchant=merchant)
        rows.append(dict(provider='OFFICIAL_BILL',message_id=f'{provider}:{order}',event=event,
                         shared_reference=f'{provider.lower()}:{order}',reference_verified=True,row=index,raw_retained=False))
    return rows
