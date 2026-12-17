"""Deliberately closed grammar: unrecognized language cannot become a fact."""
from dataclasses import dataclass
import re
from src.ai_gateway.contracts import aware
from src.api.errors import review_required

MONEY = r'(?:0|[1-9]\d{0,11})(?:\.\d{1,8})?'
NAME = r'[^;；\n#]{1,80}'
ID = r'[1-9]\d{0,9}'

@dataclass(frozen=True)
class Intent:
    workflow: str
    target_type: str
    target_id: int
    request: dict

def parse(text):
    if not isinstance(text, str) or not text.strip() or len(text.encode('utf-8')) > 4096:
        raise review_required('CORRECTION_LANGUAGE_REQUIRES_REVIEW')
    text = text.strip()
    m = re.fullmatch(rf'(?:交易|transaction)\s*#({ID})\s*(?:全部代付给|proxy for)\s+({NAME})', text, re.I)
    if m:
        return Intent('CORRECTION', 'TRANSACTION', int(m[1]),
                      {'kind':'RECLASSIFICATION','transaction_id':int(m[1]), 'proxy_person':m[2].strip()})
    m = re.fullmatch(rf'(?:交易|transaction)\s*#({ID})\s*(.+)', text, re.I)
    if m:
        parts = re.split(r'[;；]', m[2]); allocations=[]
        if not 2 <= len(parts) <= 10:
            raise review_required('AMBIGUOUS_CORRECTION_LANGUAGE')
        for part in parts:
            own = re.fullmatch(rf'\s*(?:自用|personal)\s+({MONEY})\s*',part,re.I)
            proxy = re.fullmatch(rf'\s*(?:代付给|proxy for)\s+({NAME})\s+({MONEY})\s*',part,re.I)
            if own: allocations.append({'component_type':'EXPENSE','amount':own[1],'person_name':''})
            elif proxy: allocations.append({'component_type':'RECEIVABLE','amount':proxy[2],'person_name':proxy[1].strip()})
            else: raise review_required('AMBIGUOUS_SPLIT_CORRECTION')
        return Intent('CORRECTION','TRANSACTION',int(m[1]),
                      {'kind':'RECLASSIFICATION','transaction_id':int(m[1]),'allocations':allocations})
    m = re.fullmatch(rf'应收\s*#({ID})\s+收到\s+({MONEY})\s+到账户\s*#({ID})\s+于\s*(\S+)',text)
    if m:
        try: occurred=aware(m[4])
        except (ValueError,TypeError): raise review_required('SETTLEMENT_TIME_REQUIRES_EXPLICIT_TIMEZONE')
        return Intent('CORRECTION','RECEIVABLE',int(m[1]), {'kind':'SETTLEMENT','receivable_id':int(m[1]),
                      'receiving_account_id':int(m[3]),'amount':m[2],'occurred_at':occurred})
    m = re.fullmatch(rf'(?:撤销|reverse)\s*(应收|应付|纠错|receivable|payable|correction)\s*#({ID})',text,re.I)
    if m:
        kind={'应收':'RECEIVABLE','应付':'PAYABLE','纠错':'PROPOSAL',
              'receivable':'RECEIVABLE','payable':'PAYABLE','correction':'PROPOSAL'}[m[1].lower()]
        request = {'applied_proposal_id':int(m[2])} if kind=='PROPOSAL' else {'position_type':kind,'position_id':int(m[2])}
        return Intent('REVERSAL',kind,int(m[2]),request)
    raise review_required('AMBIGUOUS_OR_UNSUPPORTED_CORRECTION_LANGUAGE')
