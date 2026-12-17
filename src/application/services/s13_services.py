"""Signed conversation diff -> explicit user confirm -> SAME audited Core Correction."""
from datetime import datetime,timedelta,timezone
import base64,hashlib,hmac,json
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from src.ai_gateway.contracts import aware
from src.ai_gateway.adapters import strict_json
from src.api.errors import ApiServiceError,conflict,validation,not_found,review_required,idempotency_conflict
from src.api.serialization import canonical_request_hash,serialize
from src.application.services.s04_services import S04ApplicationService
from src.conversational_correction.parser import parse
from src.conversational_correction.read_budget import BoundedCommandDatabase,CommandReadBudgetExceeded
from src.models.entities import CanonicalTransaction,TransactionGroup,Receivable,Payable,CorrectionProposal,FundFlowRelation,Setting,AuditLog

CANDIDATE='PrivateWealthManager-1.0-RC30-repair2'
TOKEN_VERSION=1

class S13ApplicationService:
    def __init__(self,db,*,signing_key,outbox=None):
        if not isinstance(signing_key,bytes) or len(signing_key)<32:raise ValueError('Private signing key required')
        self.db=db;self.bounded=BoundedCommandDatabase(db)
        self.core=S04ApplicationService(self.bounded);self.core.outbox=outbox
        self.key=hmac.new(signing_key,b'PWOS:S13:PREVIEW:V1',hashlib.sha256).digest()

    @staticmethod
    def _scope(requested,authorized):
        if not authorized or requested not in {'personal',authorized}:raise not_found('resource unavailable')
        return authorized

    def _seal(self,artifact):
        raw=json.dumps(artifact,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
        if len(raw)>24000:raise review_required('Preview artifact too large')
        enc=lambda b:base64.urlsafe_b64encode(b).decode().rstrip('=')
        return enc(raw)+'.'+enc(hmac.new(self.key,raw,hashlib.sha256).digest())

    def _open(self,token,scope,actor):
        if not isinstance(token,str) or len(token)>40000:raise validation('Invalid preview token')
        try:
            left,right=token.split('.')
            dec=lambda v:base64.urlsafe_b64decode(v+'='*(-len(v)%4))
            raw,sig=dec(left),dec(right)
            enc=lambda b:base64.urlsafe_b64encode(b).decode().rstrip('=')
            if enc(raw)!=left or enc(sig)!=right or not hmac.compare_digest(sig,hmac.new(self.key,raw,hashlib.sha256).digest()):raise ValueError()
            artifact=strict_json(raw)
        except (ValueError,TypeError,UnicodeError):raise validation('Preview token tampered or invalid')
        if artifact.get('candidate')!=CANDIDATE or artifact.get('version')!=TOKEN_VERSION:raise conflict('Preview candidate/version mismatch')
        if artifact.get('scope')!=scope or artifact.get('actor')!=actor:raise not_found('Preview unavailable')
        if datetime.fromisoformat(aware(artifact['expires_at']))<datetime.now(timezone.utc):raise conflict('Preview expired; request a new diff')
        if canonical_request_hash(artifact['diff'])!=artifact['diff_fingerprint']:raise conflict('Preview diff mismatch')
        return artifact

    def _target(self,intent,scope):
        with self.bounded.session() as s:
            tx=None;remaining=None
            if intent.target_type=='TRANSACTION':tx=s.get(CanonicalTransaction,intent.target_id)
            elif intent.target_type=='PROPOSAL':
                p=s.get(CorrectionProposal,intent.target_id)
                if p is None or p.scope!=scope:raise not_found('Target unavailable')
                tx=s.get(CanonicalTransaction,p.transaction_id) if p.transaction_id else None
                if tx is None:raise review_required('Existing correction type has no reversible source')
            else:
                model=Receivable if intent.target_type=='RECEIVABLE' else Payable
                pos=s.get(model,intent.target_id)
                group=s.get(TransactionGroup,pos.group_id) if pos else None
                if group is None or group.scope!=scope:raise not_found('Target unavailable')
                column=FundFlowRelation.receivable_id if intent.target_type=='RECEIVABLE' else FundFlowRelation.payable_id
                rel=s.scalar(select(FundFlowRelation).where(column==intent.target_id,
                    FundFlowRelation.relation_type!=intent.target_type+'_REVERSAL').order_by(FundFlowRelation.id).limit(1))
                tx=s.get(CanonicalTransaction,rel.transaction_id) if rel else None
                remaining=str(pos.remaining_amount)
            if tx is None or tx.scope!=scope:raise not_found('Target unavailable')
            root_id=tx.id
            if tx.event_type=='CORRECTION_RECLASSIFICATION':
                relation=s.scalar(select(FundFlowRelation).where(FundFlowRelation.transaction_id==tx.id,
                    FundFlowRelation.relation_type=='CORRECTION_RECLASSIFICATION').order_by(FundFlowRelation.id).limit(1))
                origin=json.loads(relation.metadata_json).get('original_transaction_id') if relation else None
                root=s.get(CanonicalTransaction,origin) if origin else None
                if root is None or root.scope!=scope:raise review_required('Correction root provenance incomplete')
                root_id=root.id
            return {'transaction_id':tx.id,'event_type':tx.event_type,'amount':str(tx.amount),'currency':tx.currency,
                    'effective_at':tx.effective_at or tx.occurred_at,'recorded_at':tx.recorded_at,
                    'position_type':intent.target_type,'position_id':intent.target_id,'stored_remaining':remaining,
                    'economic_root_transaction_id':root_id}

    def preview(self,payload,*,authorized_scope,actor):
        scope=self._scope(payload.get('scope','personal'),authorized_scope)
        if not actor:raise validation('Authenticated actor required')
        try:
            intent=parse(payload['text'])
            with self.bounded.request():
                before=self._target(intent,scope)
                request={**intent.request,'scope':scope}
                if 'proxy_person' in request:
                    name=request.pop('proxy_person')
                    request['allocations']=[{'component_type':'RECEIVABLE','amount':before['amount'],'person_name':name}]
                if intent.workflow=='REVERSAL':request.update(actor=actor,reason=payload['reason'])
                else:request['model_name']='S13_CONSTRAINED_USER_INTENT'
                binding=self.core.bind_authorized_scope(scope)
                try:
                    preview=(self.core.reversal_preview if intent.workflow=='REVERSAL' else self.core.correction_preview)(request)
                finally:self.core.reset_authorized_scope(binding)
            proposal_payload=preview['proposal']['payload']
            effective=aware(proposal_payload.get('occurred_at') or proposal_payload.get('effective_at') or before['effective_at'])
            diff={'before':before,'after':proposal_payload,'impact':preview['proposal']['impact'],'economic_effective_at':effective,
                  'proposal_type':preview['proposal']['proposal_type'],'state':preview['status']}
            now=datetime.now(timezone.utc) # operational token lifetime only, never financial time
            artifact={'version':TOKEN_VERSION,'candidate':CANDIDATE,'workflow':intent.workflow,'scope':scope,'actor':actor,
                      'request':request,'text_sha256':hashlib.sha256(payload['text'].encode()).hexdigest(),
                      'reason':payload['reason'],'diff':diff,'diff_fingerprint':canonical_request_hash(diff),
                      'core_fingerprint':preview['preview_fingerprint'],'target_version':preview['target_version'],
                      'issued_at':now.isoformat(),'expires_at':(now+timedelta(minutes=15)).isoformat()}
            return {'status':preview['status'],'classification':'USER_INTENT_NOT_FINANCIAL_FACT','financial_writes':0,
                    'diff':diff,'diff_fingerprint':artifact['diff_fingerprint'],'preview_token':self._seal(artifact),
                    'expires_at':artifact['expires_at'],'candidate':CANDIDATE,'confirmation_required':True}
        except CommandReadBudgetExceeded:raise review_required('CORRECTION_HISTORY_READ_BUDGET_EXCEEDED')

    def confirm(self,payload,*,authorized_scope,actor,idempotency_key):
        scope=self._scope(payload.get('scope','personal'),authorized_scope)
        if payload.get('confirmed') is not True or not actor or not idempotency_key or not 8<=len(idempotency_key)<=128:
            raise validation('Explicit confirmation and idempotency required')
        evidence=payload.get('evidence')
        if not evidence or not isinstance(evidence,dict) or not evidence.get('reference') or not str(evidence.get('reference')).strip():raise validation('Nonempty confirmation evidence reference required')
        if not payload.get('reason') or not payload['reason'].strip():raise validation('Confirmation reason required')
        recorded=aware(payload['recorded_at'])
        request_hash=canonical_request_hash({'payload':payload,'scope':scope,'actor':actor})
        storage_key='s13.confirm.'+canonical_request_hash({'key':idempotency_key,'scope':scope,'actor':actor})
        def stored(s):
            row=s.get(Setting,storage_key)
            if row is None:return None
            value=json.loads(row.value)
            if value['request_hash']!=request_hash:raise idempotency_conflict('Confirmation key reused for different intent')
            if value.get('state')!='COMPLETED':raise conflict('Confirmation state incomplete; fail closed')
            return {**value['response'],'idempotent_replay':True}
        try:
            # Core preview's rollback must own its transaction. Never execute
            # a rollback-only preview nested in the actual confirmation unit.
            with self.bounded.request(),self.bounded.session() as s:
                replay=stored(s)
                if replay is not None:return replay
            try:artifact=self._open(payload['preview_token'],scope,actor)
            except ApiServiceError:
                # Token validation may race an identical command's commit.
                # Only an exact durable completed intent can bypass expiry;
                # a new intent still fails, and unexpected errors propagate.
                with self.bounded.request(),self.bounded.session() as s:
                    replay=stored(s)
                    if replay is not None:return replay
                raise
            if artifact['diff_fingerprint']!=payload['diff_fingerprint'] or artifact['reason']!=payload['reason']:
                raise conflict('Confirmed diff/reason differs from preview')
            if datetime.fromisoformat(recorded)<datetime.fromisoformat(aware(artifact['diff']['before']['recorded_at'])):
                raise validation('Confirmation knowledge time predates original fact')
            with self.bounded.request():
                binding=self.core.bind_authorized_scope(scope)
                try:
                    fn=self.core.reversal_preview if artifact['workflow']=='REVERSAL' else self.core.correction_preview
                    try:fresh=fn(artifact['request'])
                    except ApiServiceError:
                        # A competing SAME-KEY command may have completed
                        # after our first lookup and invalidated the target.
                        # Return its durable result only on exact intent match.
                        with self.bounded.session() as s:
                            replay=stored(s)
                            if replay is not None:return replay
                        raise
                finally:self.core.reset_authorized_scope(binding)
            with self.bounded.request(),self.bounded.atomic() as s:
                replay=stored(s)
                if replay is not None:return replay # durable replay does not depend on token expiry
                if fresh['target_version']!=artifact['target_version'] or fresh['preview_fingerprint']!=artifact['core_fingerprint']:
                    raise conflict('Target changed after conversation preview')
                if fresh['status']!='READY_TO_CONFIRM':raise review_required('Deterministic correction requires review')
                row=Setting(key=storage_key,value=json.dumps({'request_hash':request_hash,'state':'RESERVED'}))
                s.add(row);s.flush() # unique key serializes concurrent PostgreSQL confirmations
                # Independent idempotency keys may still target the SAME fact.
                # This operational row serializes all representations of its
                # provenance root; financial meaning remains in Core guards.
                lock_key='s13.target.lock.'+canonical_request_hash({'scope':scope,
                    'root':artifact['diff']['before']['economic_root_transaction_id']})
                lock=s.scalar(select(Setting).where(Setting.key==lock_key).with_for_update().limit(1))
                if lock is None:
                    lock=Setting(key=lock_key,value=json.dumps({'kind':'CORRECTION_TARGET_MUTEX'}))
                    s.add(lock);s.flush()
                binding=self.core.bind_authorized_scope(scope)
                try:
                    confirm={'scope':scope,'preview_token':fresh['preview_token'],'preview_fingerprint':fresh['preview_fingerprint'],
                             'confirmed':True,'actor':actor,'reason':payload['reason'],'recorded_at':recorded,
                             'confirmation_evidence':evidence,'feedback_mode':'ONE_TIME'}
                    method=self.core.reversal_confirm if artifact['workflow']=='REVERSAL' else self.core.correction_confirm
                    result=method(confirm,idempotency_key=storage_key)
                finally:self.core.reset_authorized_scope(binding)
                if result['status']!='APPLIED':raise review_required('Core refused correction')
                response={**result,'diff_fingerprint':artifact['diff_fingerprint'],'classification':'CORE_CONFIRMED_CORRECTION',
                          'effective_at':artifact['diff']['economic_effective_at'],'recorded_at':recorded}
                row.value=json.dumps({'request_hash':request_hash,'state':'COMPLETED','response':serialize(response)},ensure_ascii=False)
                s.add(AuditLog(action='S13_CONVERSATION_CONFIRMED',payload=json.dumps({
                    'scope':scope,'actor':actor,'reason':payload['reason'],'evidence':evidence,'recorded_at':recorded,
                    'effective_at':response['effective_at'],'diff':artifact['diff'],'text_sha256':artifact['text_sha256'],
                    'diff_fingerprint':artifact['diff_fingerprint'],'core_confirmation_id':result['confirmation_id'],
                    'idempotency_key_sha256':hashlib.sha256(idempotency_key.encode()).hexdigest()},ensure_ascii=False)))
                return response
        except IntegrityError:
            with self.bounded.request(),self.bounded.session() as s:
                replay=stored(s)
                if replay is not None:return replay
            raise conflict('Concurrent correction conflict; no partial write')
        except CommandReadBudgetExceeded:raise review_required('CORRECTION_HISTORY_READ_BUDGET_EXCEEDED')
