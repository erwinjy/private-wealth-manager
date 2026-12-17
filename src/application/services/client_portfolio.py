"""Bounded bitemporal selector around the existing portfolio detail projection.

The immutable evidence JSON is already the established product hierarchy, not a
new ledger/truth store. Date-only snapshots are conservatively visible at UTC
day-end; unknown intraday timing is never invented. Oversized histories/payloads
fail closed rather than calculating an amount from a truncated page.
"""
from datetime import datetime, time, timezone, date
from decimal import Decimal
import json
from sqlalchemy import func, select
from src.application.services.client_accounts import ClientAccountsService
from src.application.services.client_first_member import ClientFirstMemberService
from src.application.services.s10_services import _cutoff, _instant
from src.models.entities import PortfolioSnapshotEvidence
from src.services.portfolio_detail import PortfolioDetailService, MODULE_TITLES

class SelectedPortfolioEvidence:
    """Production selector for PortfolioDetailService's existing snapshot port."""
    def __init__(self, selected): self.selected = selected
    def latest_payload(self, scope, day): return self.selected

class ClientPortfolioService:
    def __init__(self, db): self.db = db

    def detail(self, *, identity, module_id, economic_as_of, knowledge_as_of=None, cursor=0, limit=50, evidence_id=None):
        identity = ClientAccountsService.identity(identity)
        if module_id not in MODULE_TITLES: raise ValueError('unsupported portfolio module')
        if type(cursor) is not int or cursor < 0 or type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError('bounded product page required')
        if cursor and evidence_id is None:
            raise ValueError('paged products require the pinned evidence identity')
        economic = datetime.fromisoformat(_cutoff(economic_as_of, 'economic_as_of'))
        known = datetime.fromisoformat(_cutoff(knowledge_as_of, 'knowledge_as_of')) if knowledge_as_of else None
        with self.db.session() as session:
            ClientFirstMemberService.binding(session, identity)
            # Only small identity/time/length columns are materialized. No lifetime
            # JSON eager-load. A bounded history overflow is an explicit error.
            query = select(PortfolioSnapshotEvidence.id, PortfolioSnapshotEvidence.snapshot_date,
                           PortfolioSnapshotEvidence.created_at, func.length(PortfolioSnapshotEvidence.payload_json).label('size')).where(
                PortfolioSnapshotEvidence.scope == identity['financial_scope'],
                PortfolioSnapshotEvidence.snapshot_date <= economic.date().isoformat())
            if evidence_id is not None: query = query.where(PortfolioSnapshotEvidence.id == evidence_id)
            rows = session.execute(query.order_by(PortfolioSnapshotEvidence.snapshot_date.desc(),
                PortfolioSnapshotEvidence.id.desc()).limit(201)).all()
            if len(rows)>200: raise ValueError('PORTFOLIO_HISTORY_WINDOW_REVIEW_REQUIRED')
            selected = None
            for row in rows:
                effective = datetime.combine(date.fromisoformat(row.snapshot_date),time.max,timezone.utc)
                recorded = datetime.fromisoformat(_instant(row.created_at,'evidence recorded time'))
                if effective <= economic and (known is None or recorded <= known):
                    selected = row; break
            if selected is None:
                if evidence_id is not None: raise LookupError('portfolio evidence unavailable at requested cutoff')
                return {'module_id':module_id,'title':MODULE_TITLES[module_id],'status':'UNAVAILABLE',
                    'items':[],'next_cursor':None,'evidence_id':None,'snapshot_date':None,'source_file_sha256':None,
                    'amount':None,'amount_status':'UNKNOWN','classification_status':'UNKNOWN',
                    'economic_as_of':economic_as_of,'knowledge_as_of':knowledge_as_of,'date_precision':'DAY'}
            if selected.size > 1024*1024: raise ValueError('PORTFOLIO_PAYLOAD_LIMIT_REVIEW_REQUIRED')
            row = session.scalar(select(PortfolioSnapshotEvidence).where(PortfolioSnapshotEvidence.id==selected.id,
                PortfolioSnapshotEvidence.scope==identity['financial_scope']).limit(1))
            if row.currency != 'CNY':
                # The inherited projection and this UI are CNY-only. Never label
                # an unsupported-currency amount as CNY or invent an FX rate.
                raise ValueError('PORTFOLIO_CURRENCY_REVIEW_REQUIRED')
            payload = json.loads(row.payload_json,parse_float=Decimal)
            accounts = payload.get('accounts') or []
            if not isinstance(accounts,list) or len(accounts)>100: raise ValueError('PORTFOLIO_HIERARCHY_REVIEW_REQUIRED')
            child_count=0
            for account in accounts:
                items=account.get('items') or []
                if not isinstance(items,list): raise ValueError('invalid portfolio hierarchy')
                child_count+=len(items)+sum(len(item.get('subitems') or []) for item in items)
            if child_count>1000: raise ValueError('PORTFOLIO_PRODUCT_LIMIT_REVIEW_REQUIRED')
            selected_payload={'payload':payload,'evidence':{'id':row.id,'snapshot_date':row.snapshot_date,
                'portfolio_total':row.portfolio_total,'totals_status':row.totals_status,
                'classification_status':row.classification_status,'confidence':row.confidence}}
            projection=PortfolioDetailService(self.db)
            projection.snapshots=SelectedPortfolioEvidence(selected_payload)
            result=projection.build(module_id,scope=identity['financial_scope'],day=economic_as_of)
            products=[]
            for account in result['accounts']:
                for group in account['groups']:
                    for product in group['products']:
                        products.append({**product,'ordinal':len(products)+1,'account_name':account['name'],
                                         'group_name':group['name']})
            page=[product for product in products if product['ordinal']>cursor][:limit+1]
            return {'module_id':module_id,'title':result['title'],'status':'PARTIAL',
                'items':page[:limit],'next_cursor':page[limit-1]['ordinal'] if len(page)>limit else None,
                'evidence_id':row.id,'snapshot_date':row.snapshot_date,'source_file_sha256':row.source_file_sha256 or None,
                'amount':result['amount'],'amount_status':result['amount_status'],
                'classification_status':result['classification_status'],'economic_as_of':economic_as_of,
                'knowledge_as_of':knowledge_as_of,'date_precision':'DAY'}
