"""Operational AI orchestration; never creates canonical, journal or evidence facts."""
import json
from sqlalchemy.exc import IntegrityError
from src.models.entities import AuditLog, Setting
from src.application.services.s04_services import S04ApplicationService
from src.api.errors import conflict, idempotency_conflict, validation, not_found
from src.ai_gateway.contracts import ModelRegistry, aware, exact
from src.ai_gateway.gateway import AIGateway
from src.ai_gateway.privacy import context_from_truth, digest, dumps, redact_text
from src.ai_gateway.read_budget import BoundedReadDatabase, ContextReadBudgetExceeded
from src.api.errors import review_required


class S12ApplicationService:
    def __init__(self, db, *, registry=None, secrets=None):
        self.db = db
        self.core = S04ApplicationService(BoundedReadDatabase(db))
        self.gateway = AIGateway(registry or ModelRegistry(), secrets)

    @staticmethod
    def _scope(scope, authorized_scope):
        if not authorized_scope or scope not in {'personal', authorized_scope}:
            raise not_found('resource unavailable')
        return authorized_scope

    def context(self, *, scope, authorized_scope, economic_as_of, knowledge_as_of=None, currency='CNY'):
        scoped = self._scope(scope, authorized_scope)
        economic = aware(economic_as_of)
        knowledge = aware(knowledge_as_of) if knowledge_as_of else None
        token = self.core.bind_authorized_scope(scoped)
        try:
            return context_from_truth(self.core.financial_truth(
                scope=scoped, economic_as_of=economic, knowledge_as_of=knowledge, currency=currency))
        except ContextReadBudgetExceeded:
            raise review_required('AI context read budget exceeded; no partial financial projection returned',
                                  reason='CONTEXT_READ_BUDGET_EXCEEDED') from None
        finally:
            self.core.reset_authorized_scope(token)

    def analyze(self, payload, *, authorized_scope, actor, idempotency_key):
        try:
            # Immutable per-request snapshot: configuration changes cannot alter an
            # already reserved request midway through routing or transport.
            gateway = AIGateway(self.gateway.registry, self.gateway.secrets)
            scope = self._scope(payload.get('scope', 'personal'), authorized_scope)
            if not isinstance(actor, str) or not actor.strip():
                raise ValueError('Authenticated actor required')
            if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 128:
                raise ValueError('Bounded idempotency key required')
            when = aware(payload['requested_at'])
            context = self.context(scope=scope, authorized_scope=scope,
                                   economic_as_of=payload['economic_as_of'],
                                   knowledge_as_of=payload.get('knowledge_as_of'), currency=payload.get('currency', 'CNY'))
            question, _ = redact_text(payload.get('question', ''))
            # Include hash of original intent, never retain plaintext sensitive prompt.
            keys = payload.get('model_keys')
            if not keys:
                keys = gateway.registry.route(payload.get('task') or 'analysis',
                    selected_key=payload.get('selected_model_key'), allow_fallback=payload.get('allow_fallback', False))
            elif payload.get('selected_model_key') or payload.get('task'):
                raise ValueError('Use explicit legacy keys OR task/manual selection, not both')
            intent = {'scope': scope, 'actor': actor, 'payload_hash': digest(payload)}
            request_hash = digest(intent)
            key = 's12.request.' + digest({'scope': scope, 'key': idempotency_key})
            # Validate routing/permissions/budget before an operational reservation or network call.
            if not isinstance(keys, list) or not 1 <= len(keys) <= 3 or len(set(keys)) != len(keys):
                raise ValueError('Bounded distinct routing keys required')
            exact(payload['budget'])
            for model_key in keys:
                config = gateway.registry.get(model_key)
                if config.cloud and not (payload.get('cloud_consent') is True and config.cloud_allowed):
                    raise ValueError('Explicit cloud consent required')
        except (ValueError, KeyError, TypeError) as exc:
            raise validation('Invalid AI request: ' + str(exc)) from None
        try:
            # Existing Database.atomic / PostgreSQLDatabase.atomic supplies the correct dialect.
            with self.db.atomic() as session:
                row = session.get(Setting, key)
                if row:
                    stored = json.loads(row.value)
                    if stored['request_hash'] != request_hash:
                        raise idempotency_conflict('AI request key reused with different intent')
                    if stored['state'] != 'COMPLETE':
                        raise conflict('AI request already reserved; explicit recovery required')
                    return {**stored['response'], 'idempotent_replay': True}
                session.add(Setting(key=key, value=dumps({'request_hash': request_hash, 'state': 'RESERVED'})))
                session.flush()
        except IntegrityError:
            raise conflict('Concurrent AI request reservation; retry the same key') from None
        try:
            def read_tool(name):
                # Tool arguments cannot override tenant/time; only existing aggregate projection.
                if name == 'financial_summary':
                    return context
                if name == 'attention_summary':
                    return {name: context[name] for name in ('status', 'quality', 'missing_count',
                                                             'estimate_count', 'contradiction_count')}
                raise ValueError('Unauthorized read tool')
            response = gateway.analyze(keys=keys, context=context, question=question,
                                            cloud_consent=payload.get('cloud_consent', False),
                                            budget=payload['budget'], budget_currency=payload['budget_currency'],
                                            requested_at=when, read_tool=read_tool, task=payload.get('task') or 'analysis')
        except ValueError as exc:
            response = {'status': 'REVIEW_REQUIRED', 'reason': 'REQUEST_POLICY_REJECTED',
                        'classification': 'AI_UNTRUSTED_ANALYSIS', 'analysis': None,
                        'financial_writes': 0, 'cost': None, 'cost_status': 'UNKNOWN'}
        response.update({'request_fingerprint': request_hash, 'idempotent_replay': False,
                         'requested_at': when, 'context_sha256': digest(context)})
        with self.db.atomic() as session:
            row = session.get(Setting, key)
            stored = json.loads(row.value)
            if stored != {'request_hash': request_hash, 'state': 'RESERVED'}:
                raise conflict('AI reservation changed; refusing inconsistent completion')
            row.value = dumps({'request_hash': request_hash, 'state': 'COMPLETE', 'response': response})
            # Operational metadata only, no prompt/response/real transaction-level records.
            session.add(AuditLog(action='S12_ANALYSIS', payload=dumps({
                'scope_hash': digest(scope), 'actor_hash': digest(actor), 'request_hash': request_hash,
                'context_sha256': digest(context), 'output_sha256': response.get('output_sha256'),
                'status': response['status'], 'usage': response.get('usage'), 'cost': response.get('cost'),
                'rate_card_version': response.get('rate_card_version'), 'requested_at': when,
                'latency_ms': response.get('latency_ms'), 'financial_writes': 0})))
        return response
