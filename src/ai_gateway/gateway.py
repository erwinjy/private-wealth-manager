"""Bounded routing, permissions, usage and read-only tool execution."""
from time import perf_counter
from datetime import datetime
from copy import deepcopy
from .adapters import HTTPModelAdapter, INSTRUCTION
from .contracts import aware, exact
from .privacy import digest, dumps, redact_text
from .failures import FAILURE_CODES


class AIGateway:
    def __init__(self, registry, secrets=None):
        self.registry = registry
        self.secrets = secrets

    def capabilities(self):
        models = []
        for c in self.registry.entries():
            configured = HTTPModelAdapter(c, self.secrets).configured()
            models.append({'key': c.key, 'provider': c.provider, 'model': c.model,
                           'capabilities': list(c.capabilities), 'configured': configured,
                           'live': False, 'state': 'CONFIGURED_UNVERIFIED' if configured else 'NOT_CONFIGURED'})
        return {'capability': 'ai.gateway', 'accounting_authority': False,
                'financial_write_tools': False, 'cloud_default': False,
                'models': models}

    def analyze(self, *, keys, context, question, cloud_consent, budget, budget_currency, requested_at, read_tool, task='analysis'):
        if task not in {'chat','analysis','coding','summarize','research','structured_output'}:
            raise ValueError('Unsupported task')
        if not isinstance(keys, list) or not 1 <= len(keys) <= 3 or len(set(keys)) != len(keys):
            raise ValueError('One to three distinct explicit routing keys required')
        when = aware(requested_at)
        budget = exact(budget)
        safe_question, redactions = redact_text(question)
        attempts = []
        for key in keys:
            config = self.registry.get(key)
            if 'explain_summary' not in config.capabilities:
                raise ValueError('Model does not support requested task')
            if config.cloud and not (cloud_consent is True and config.cloud_allowed):
                raise ValueError('Cloud requires administrator enablement AND explicit request consent')
            evidence = {'task': task, 'instruction': INSTRUCTION,
                        'context': context,
                        # Names/free-text counterparties cannot be reliably anonymized using regex.
                        # No free-form question is exported to cloud, even after consent.
                        'question': 'Explain the supplied anonymized summary and evidence gaps.' if config.cloud else safe_question}
            encoded = dumps(evidence).encode('utf-8')
            if len(encoded) > config.context_bytes:
                raise ValueError('Context budget exceeded; no silent truncation')
            rate = config.rate_card
            if rate and datetime.fromisoformat(aware(rate.effective_at)) > datetime.fromisoformat(when):
                raise ValueError('Future rate card cannot determine current cost')
            if rate and rate.currency != budget_currency:
                raise ValueError('Rate card and budget currencies must match')
            if config.cloud and rate is None:
                raise ValueError('Cloud requires explicit versioned rate card; unknown cost not free')
            if rate and rate.cost(len(encoded), config.output_limit) > budget:
                raise ValueError('Conservative per-request cost budget exceeded')
            adapter = HTTPModelAdapter(config, self.secrets)
            if not adapter.configured():
                attempts.append({'key': key, 'state': 'NOT_CONFIGURED', 'called': False})
                continue
            start = perf_counter()
            result = adapter.propose(evidence)
            elapsed = int((perf_counter() - start) * 1000)
            attempts.append({'key': key, 'state': result.status, 'called': True})
            if result.status != 'CONNECTED':
                # Explicit routing list is the opt-in fallback contract. Only a
                # non-billable local failure may continue. Cloud consent and cost
                # validation remain enforced for the next configured provider.
                if config.provider == 'local' and key != keys[-1]:
                    continue
                # A failed billable request may have unknown cost. Never retry/fallback silently.
                return {'status': 'UNAVAILABLE', 'classification': 'AI_UNTRUSTED_ANALYSIS',
                        'analysis': None, 'financial_writes': 0, 'attempts': attempts,
                        'usage': None, 'cost': None, 'cost_status': 'UNKNOWN',
                        'reason': result.reason if result.reason in FAILURE_CODES else 'TRANSPORT_OR_PROTOCOL_FAILURE',
                        'latency_ms': elapsed}
            value = result.facts[0]
            usage = value['usage']
            if usage['output_units'] > config.output_limit or usage['input_units'] > len(encoded):
                return {'status': 'REVIEW_REQUIRED', 'classification': 'AI_UNTRUSTED_ANALYSIS',
                        'analysis': None, 'financial_writes': 0, 'attempts': attempts,
                        'usage': usage, 'cost': None, 'cost_status': 'UNKNOWN',
                        'reason': 'USAGE_BUDGET_CONTRADICTION', 'latency_ms': elapsed}
            if value['tool_calls'] and 'read_tools' not in config.capabilities:
                return {'status': 'REVIEW_REQUIRED', 'classification': 'AI_UNTRUSTED_ANALYSIS',
                        'analysis': None, 'financial_writes': 0, 'attempts': attempts,
                        'usage': usage, 'cost': None, 'cost_status': 'UNKNOWN',
                        'reason': 'UNSUPPORTED_TOOL_CAPABILITY', 'latency_ms': elapsed}
            text, output_redactions = redact_text(value['analysis'])
            # Cache only inside this scoped request; retain every requested result.
            # No cache of financial truth across requests/cutoffs/households.
            tool_cache, tool_results = {}, []
            for call in value['tool_calls']:
                name = call['name']
                if name not in tool_cache:
                    tool_cache[name] = deepcopy(read_tool(name))
                tool_results.append({'name': name, 'result': deepcopy(tool_cache[name])})
            return {'status': 'ANALYSIS_ONLY', 'classification': 'AI_UNTRUSTED_ANALYSIS',
                    'analysis': text, 'financial_writes': 0, 'model_key': key,
                    'provider': config.provider, 'model': config.model, 'attempts': attempts,
                    'usage': usage, 'cost': format(rate.cost(usage['input_units'], usage['output_units']), 'f') if rate else None,
                    'cost_status': 'CALCULATED' if rate else 'UNKNOWN',
                    'cost_currency': rate.currency if rate else None,
                    'rate_card_version': rate.version if rate else None,
                    'tool_results': tool_results, 'context_sha256': digest(context),
                    'output_sha256': digest(text), 'redactions': redactions + output_redactions,
                    'latency_ms': elapsed, 'provider_live_observed_this_call': True,
                    'evidence_quality': context['quality'], 'evidence_status': context['status'],
                    'economic_as_of': context['economic_as_of'], 'knowledge_as_of': context['knowledge_as_of'],
                    'truth_mode': context['truth_mode']}
        return {'status': 'UNAVAILABLE', 'classification': 'AI_UNTRUSTED_ANALYSIS',
                'analysis': None, 'financial_writes': 0, 'attempts': attempts,
                'usage': None, 'cost': None, 'cost_status': 'UNKNOWN', 'reason': 'NOT_CONFIGURED'}
