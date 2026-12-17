from datetime import datetime,timezone
from decimal import Decimal
import re
from src.ai_gateway.contracts import aware

VALUES={
    'report_detail':{'BRIEF','DETAILED'},
    'category_review':{'CONFIRM_EACH','SHOW_CANDIDATES'},
    'expense_category_hint':{'FOOD','TRANSPORT','SHOPPING','HEALTH','OTHER'},
    'correction_habit':{'PROXY','SPLIT','RECEIVABLE_SETTLEMENT','REVERSAL'},
    'investment_style':{'CONSERVATIVE','BALANCED','GROWTH'},
    'decision_style':{'CHECKLIST','EXPLORATION'},
    'avoid_leverage':{'YES','NO'},
    'locale':{'ZH','EN'},
}

def timestamp(value):
    return datetime.fromisoformat(aware(value)).isoformat(timespec='microseconds')

def preference(key,value):
    if key not in VALUES or value not in VALUES[key]:raise ValueError('Unsupported structured preference')
    return key,value

def identity(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',value):
        raise ValueError('Stable bounded identity/reference required')
    return value

def confidence(count,total):
    return str(Decimal(count)/Decimal(total)) if total else '0'

def technical_now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')
