"""Real inference checks through the Gateway, with a fixed synthetic context.

The operational reservation prevents an uncertain billable request from being
silently repeated. Neither household records nor user prompts enter this call.
"""
import json
from datetime import datetime, timezone
from sqlalchemy.exc import IntegrityError
from src.ai_gateway.gateway import AIGateway
from src.ai_gateway.privacy import digest, dumps
from src.api.errors import conflict, idempotency_conflict, validation
from src.models.entities import Setting, AuditLog


def check_inference(models, key, *, actor, idempotency_key, cloud_consent=False,
                    budget='0', budget_currency='USD'):
    if not models.can_configure(actor):
        raise validation('Model configuration administrator required')
    if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key) <= 128:
        raise validation('Bounded idempotency key required')
    models.synchronize()
    gateway = AIGateway(models.service.gateway.registry, models.service.gateway.secrets)
    try:
        config = gateway.registry.get(key)
        if not config.enabled:
            raise ValueError('Enable the saved model before testing')
        if config.cloud and not (cloud_consent is True and config.cloud_allowed):
            raise ValueError('Explicit permission required for this cloud test')
        from src.ai_gateway.contracts import exact
        exact(budget)
    except (ValueError, KeyError, TypeError) as exc:
        raise validation(str(exc)) from None
    identity = {'actor':actor, 'model':key, 'config':digest(repr(config)),
                'cloud_consent':cloud_consent, 'budget':budget, 'currency':budget_currency}
    fingerprint = digest(identity)
    reservation = 's12.inference-check.' + digest([actor, idempotency_key])
    db = models.service.db
    try:
        with db.atomic() as session:
            stored = session.get(Setting, reservation)
            if stored:
                value = json.loads(stored.value)
                if value['fingerprint'] != fingerprint:
                    raise idempotency_conflict('Inference test key reused with another intent')
                if value['state'] != 'COMPLETE':
                    raise conflict('Test outcome uncertain; inspect the original request')
                return {**value['response'], 'idempotent_replay':True}
            session.add(Setting(key=reservation, value=dumps({'fingerprint':fingerprint,'state':'RESERVED'})))
            session.flush()
    except IntegrityError:
        raise conflict('Test already reserved; reuse the same request key') from None
    now = datetime.now(timezone.utc).isoformat()
    context = {'quality':'SYNTHETIC_TEST_ONLY', 'status':'SYNTHETIC_TEST_ONLY',
               'economic_as_of':now, 'knowledge_as_of':now, 'truth_mode':'SYNTHETIC_CONNECTION_TEST',
               'test':'No household data. Reply that the connection test succeeded.'}
    try:
        result = gateway.analyze(keys=[key], context=context, question='确认测试连接可以回答。',
            cloud_consent=cloud_consent, budget=budget, budget_currency=budget_currency,
            requested_at=now, read_tool=lambda _:context, task='chat')
    except ValueError as error:
        reasons = {
            'Cloud requires explicit versioned rate card; unknown cost not free': 'PRICE_NOT_CONFIGURED',
            'Future rate card cannot determine current cost': 'PRICE_NOT_EFFECTIVE',
            'Rate card and budget currencies must match': 'BUDGET_CURRENCY_MISMATCH',
            'Conservative per-request cost budget exceeded': 'REQUEST_BUDGET_EXCEEDED',
            'Context budget exceeded; no silent truncation': 'CONTEXT_LIMIT_EXCEEDED',
            'Model does not support requested task': 'MODEL_TASK_UNSUPPORTED',
        }
        result = {'status':'REVIEW_REQUIRED', 'reason':reasons.get(str(error), 'CHECK_PERMISSION_PRICE_AND_BUDGET'),
                  'analysis':None, 'financial_writes':0, 'cost':None,'cost_status':'UNKNOWN'}
    verified = result.get('status') == 'ANALYSIS_ONLY' and result.get('provider_live_observed_this_call') is True
    response = {**result, 'inference_verified':verified, 'synthetic_context_only':True,
                'financial_writes':0, 'idempotent_replay':False, 'requested_at':now,
                'classification':'AI_UNTRUSTED_ANALYSIS', 'context_sha256':digest(context),
                'request_fingerprint':fingerprint}
    with db.atomic() as session:
        stored = session.get(Setting, reservation)
        if json.loads(stored.value) != {'fingerprint':fingerprint,'state':'RESERVED'}:
            raise conflict('Test reservation changed')
        stored.value = dumps({'fingerprint':fingerprint,'state':'COMPLETE','response':response})
        session.add(AuditLog(action='S12_INFERENCE_CHECK',payload=dumps({
            'actor_hash':digest(actor),'model_key':key,'status':result['status'],
            'inference_verified':verified,'usage':result.get('usage'),'cost':result.get('cost'),
            'financial_writes':0,'synthetic_context_only':True,'requested_at':now})))
    return response
