"""Collection -> parse -> correlate -> classify -> optional confirmed posting."""
import re
from dataclasses import asdict
import hashlib
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from sqlalchemy import select
from src.importers.transaction_parser import parse_message, parse_official_bill
from src.models.entities import MerchantRule, CanonicalTransaction, AuditLog
from src.services.general_ledger import GeneralLedger, canonical_json
from src.services.fund_flow import UnifiedLedger

CATEGORY_KEYWORDS={
    '餐饮':('餐厅','餐饮','咖啡','外卖','美团'), '交通':('地铁','公交','滴滴','加油','铁路'),
    '居住':('房租','物业','水费','电费','燃气'), '医疗':('医院','药房','医疗'),
    '教育':('学校','课程','教育'), '购物':('超市','商城','便利店','淘宝','京东'),
    '娱乐':('影院','游戏','视频','音乐'), '保险':('保险',),
}


def merchant_key(value):return re.sub(r'[^0-9a-z\u4e00-\u9fff]','',value.casefold())[:80] or 'unknown'


class TransactionPipeline:
    def __init__(self,db):
        self.db=db;self.ledger=GeneralLedger(db);self.unified=UnifiedLedger(db)
        from src.services.s07.ingestion import S07IngestionService
        self.s07=S07IngestionService(db)

    def category(self,scope,merchant):
        key=merchant_key(merchant)
        with self.db.session() as s:
            rule=s.scalar(select(MerchantRule).where(MerchantRule.scope==scope,MerchantRule.merchant_key==key))
            if rule:return dict(category=rule.category,status='LEARNED',confidence=str(rule.confidence))
        for category,words in CATEGORY_KEYWORDS.items():
            if any(word.casefold() in merchant.casefold() for word in words):return dict(category=category,status='RULE',confidence='.7')
        return dict(category='待分类',status='UNKNOWN',confidence='0')

    def learn(self,scope,merchant,category):
        if not category.strip() or category=='待分类':raise ValueError('确认后的分类不能为空')
        key=merchant_key(merchant)
        with self.db.session() as s:
            row=s.scalar(select(MerchantRule).where(MerchantRule.scope==scope,MerchantRule.merchant_key==key))
            if row:
                row.category=category.strip();row.confirmed_count+=1;row.confidence=min(Decimal('1'),Decimal('.75')+Decimal(row.confirmed_count)*Decimal('.05'));row.updated_at=datetime.now(timezone.utc).isoformat()
            else:s.add(MerchantRule(scope=scope,merchant_key=key,category=category.strip(),confidence=Decimal('.8')))
            s.add(AuditLog(action='RECONCILIATION',payload=canonical_json({'operation':'LEARN_MERCHANT','scope':scope,'merchant_key':key,'category':category.strip()})))

    def collect_message(self,scope,provider,message_id,text,received_at):
        parsed=parse_message(provider,message_id,text,received_at)
        from src.services.s07.contracts import IngestionEnvelope
        event=parsed['event']
        result=self.s07.ingest(IngestionEnvelope(
            scope=scope,
            provider=parsed['provider'],
            source_kind='notification',
            external_id=parsed['message_id'],
            payload_hash=hashlib.sha256(text.encode('utf-8')).hexdigest(),
            received_at=received_at,
            observed_at=event['occurred_at'],
            effective_at=event['occurred_at'],
            event_type=event['event_type'],
            amount=event['amount'],
            currency=event['currency'],
            merchant=event.get('merchant') or 'UNKNOWN',
            confidence=Decimal('.98') if parsed['reference_verified'] else Decimal('.80'),
            reference=parsed['shared_reference'],
            reference_verified=parsed['reference_verified'],
            metadata={'parser':'transaction_parser'},
        ))
        return result|{'event':parsed['event'],'classification':self.category(scope,parsed['event']['merchant']),
                       'reference_verified':parsed['reference_verified']}

    def collect_bill(self,scope,provider,content):
        from src.services.s07.contracts import IngestionEnvelope
        results=[]
        for row in parse_official_bill(provider,content):
            event=row['event']
            result=self.s07.ingest(IngestionEnvelope(
                scope=scope, provider=row['provider'], source_kind='statement_row',
                external_id=row['message_id'],
                payload_hash=hashlib.sha256(canonical_json(row).encode('utf-8')).hexdigest(),
                received_at=event['occurred_at'], observed_at=event['occurred_at'],
                effective_at=event['occurred_at'], event_type=event['event_type'],
                amount=event['amount'], currency=event['currency'],
                merchant=event.get('merchant') or 'UNKNOWN', confidence=Decimal('1'),
                reference=row['shared_reference'], reference_verified=True,
                metadata={'parser':'official_bill','row':row['row']},
            ))
            results.append(result|{'event':event,'row':row['row']})
        return results

    def subscription_page(self, scope, as_of, *, knowledge_as_of=None, limit=200, cursor=None):
        """Return a page of recurring *patterns*, not a page of source transactions.

        RC18.1 scans a bounded analytical history in SQL chunks, computes recurring
        candidates from the complete bounded history, and only then paginates the
        resulting patterns. Changing the API page size therefore cannot change
        whether a pattern exists.

        ``knowledge_as_of`` enforces bitemporal visibility through recorded_at.
        """
        cutoff = datetime.fromisoformat(as_of)
        if cutoff.tzinfo is None:
            raise ValueError('Aware cutoff required')
        cutoff = cutoff.astimezone(timezone.utc)
        known = None
        if knowledge_as_of is not None:
            known = datetime.fromisoformat(knowledge_as_of)
            if known.tzinfo is None:
                raise ValueError('Aware knowledge cutoff required')
            known = known.astimezone(timezone.utc)

        if not isinstance(limit, int) or limit < 1 or limit > 500:
            raise ValueError('limit must be between 1 and 500')
        pattern_offset = int(cursor or 0)
        if pattern_offset < 0:
            raise ValueError('cursor must be a non-negative pattern offset')

        supported = ('CASH_EXPENSE', 'CARD_EXPENSE', 'EXPENSE', 'INCOME', 'DIVIDEND')
        history_start = (cutoff - timedelta(days=820)).isoformat()
        cutoff_iso = cutoff.isoformat()
        known_iso = known.isoformat() if known is not None else None
        chunk_size = 2000
        max_source_rows = 250000
        last_id = 0
        scanned = 0
        events = []

        from src.services.s07.recurring import RecurringEngine, RecurringEvent
        while True:
            with self.db.session() as s:
                query = select(
                    CanonicalTransaction.id,
                    CanonicalTransaction.merchant,
                    CanonicalTransaction.currency,
                    CanonicalTransaction.amount,
                    CanonicalTransaction.effective_at,
                    CanonicalTransaction.recorded_at,
                    CanonicalTransaction.event_type,
                ).where(
                    CanonicalTransaction.scope == scope,
                    CanonicalTransaction.status == 'VERIFIED',
                    CanonicalTransaction.event_type.in_(supported),
                    CanonicalTransaction.effective_at >= history_start,
                    CanonicalTransaction.effective_at <= cutoff_iso,
                    CanonicalTransaction.id > last_id,
                )
                if known_iso is not None:
                    query = query.where(CanonicalTransaction.recorded_at <= known_iso)
                rows = s.execute(
                    query.order_by(CanonicalTransaction.id).limit(chunk_size + 1)
                ).all()

            if not rows:
                break
            page_rows = rows[:chunk_size]
            for row in page_rows:
                events.append(RecurringEvent(
                    transaction_id=row.id,
                    merchant=row.merchant,
                    currency=row.currency,
                    amount=row.amount,
                    effective_at=row.effective_at,
                    recorded_at=row.recorded_at,
                    direction=('INFLOW' if row.event_type in {'INCOME', 'DIVIDEND'} else 'OUTFLOW'),
                ))
            scanned += len(page_rows)
            if scanned > max_source_rows:
                raise ValueError(
                    'recurring analytical window exceeds the 250000-row safety bound'
                )
            last_id = page_rows[-1].id
            if len(rows) <= chunk_size:
                break

        candidates = RecurringEngine().detect(
            events, as_of=cutoff_iso, knowledge_as_of=known_iso
        )
        page_items = candidates[pattern_offset:pattern_offset + limit]
        has_more = pattern_offset + limit < len(candidates)
        items = [asdict(item) for item in page_items]
        for item in items:
            item['status'] = item['status'].value

        return {
            'items': items,
            'limit': limit,
            'cursor': pattern_offset or None,
            'next_cursor': pattern_offset + limit if has_more else None,
            # Backward-compatible field retained for RC18 callers.  The real
            # analytical scan size is exposed separately below.
            'source_row_count': min(scanned, limit),
            'source_scan_count': scanned,
            'pattern_count': len(candidates),
            'knowledge_as_of': known_iso,
        }

    def subscriptions(self,scope,as_of,*,knowledge_as_of=None,limit=200,cursor=None):
        """Compatibility adapter retaining the pre-S07 list return type."""
        return self.subscription_page(
            scope, as_of, knowledge_as_of=knowledge_as_of, limit=limit, cursor=cursor
        )['items']

    def post_confirmed(self,transaction_id,category='待分类',asset='ASSET:cash',liability='LIABILITY:card'):
        with self.db.session() as s:tx=s.get(CanonicalTransaction,transaction_id)
        if not tx:raise ValueError('Transaction not found')
        expense='EXPENSE:'+category
        accounts={
            'CASH_EXPENSE':(expense,asset),'CARD_EXPENSE':(expense,liability),'CARD_REPAYMENT':(liability,asset),
            'CASH_REFUND':(asset,expense),'CARD_REFUND':(liability,expense),'TRANSFER':('ASSET:destination',asset),
            'FUND_PURCHASE':('ASSET:fund',asset),'INCOME':(asset,'INCOME:income'),'DIVIDEND':(asset,'INCOME:dividend'),
            'INTEREST':('EXPENSE:interest',asset),
        }
        if tx.event_type not in accounts:raise ValueError('Opening balances require separate confirmation')
        return self.unified.post_imported_transaction(tx.id,*accounts[tx.event_type],confirmed=True)
