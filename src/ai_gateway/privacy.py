"""Anonymized whitelist projection; cloud never receives arbitrary user text."""
import hashlib
import json
import re
from decimal import Decimal
from src.providers.secrets import public_context


PATTERNS = (
    re.compile(r'(?i)(?:bearer\s+|sk-)[A-Za-z0-9_.-]{8,}'),
    re.compile(r'(?i)(?:password|api[_-]?key|token|secret)\s*[:=]\s*[^\s,;]+'),
    re.compile(r'(?<!\d)\d{15,19}[Xx]?(?!\d)'),
    re.compile(r'(?<!\d)1[3-9]\d{9}(?!\d)'),
    re.compile(r'[A-Za-z0-9_.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'),
)


def redact_text(value):
    if not isinstance(value, str) or len(value) > 12000:
        raise ValueError('Bounded text required')
    count = 0
    for pattern in PATTERNS:
        value, n = pattern.subn('[REDACTED]', value)
        count += n
    return value, count


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(dumps(value).encode('utf-8')).hexdigest()


def context_from_truth(truth):
    # Never copy names, counterparties, raw text, account IDs or transaction rows.
    components = {}
    for name in ('assets', 'financial_assets', 'non_financial_assets', 'cash',
                 'investment_assets', 'receivables', 'liabilities', 'payables'):
        value = truth.get('components', {}).get(name)
        if isinstance(value, float):
            raise ValueError('Canonical context money must not be float')
        if value is not None:
            money = Decimal(str(value))
            if not money.is_finite():
                raise ValueError('Finite context money required')
            value = str(money)
        components[name] = value
    return public_context({
        'classification': 'DETERMINISTIC_CORE_READ_ONLY',
        'components': components,
        'status': truth.get('status', 'UNKNOWN'),
        'quality': truth.get('quality', 'UNKNOWN'),
        'truth_mode': truth.get('truth_mode'),
        'economic_as_of': truth['economic_as_of'],
        'knowledge_as_of': truth.get('knowledge_as_of'),
        'missing_count': len(truth.get('missing') or []),
        'estimate_count': len(truth.get('estimates') or []),
        'contradiction_count': len(truth.get('contradictions') or []),
        'provenance': {'source': 'FinancialTruthService', 'core_baseline': 'RC7'},
        'instruction': 'UNKNOWN, PENDING, REVIEW_REQUIRED and gaps must remain explicit; no invented facts.'})
