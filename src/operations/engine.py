"""Durable fail-closed orchestration; all privileged effects stay in enrolled ops."""
import hashlib
from .contracts import Intent,Operation,Proof,Refused,plan,MUTATING_STEPS,TERMINAL
from .release_contract import canonical


class Engine:
    def __init__(self,store,operations,*,admin_grants):
        self.store,self.ops=store,operations
        self.grants=frozenset(tuple(x) for x in admin_grants)
        if not self.grants:raise Refused('ENROLLED_ADMIN_REQUIRED')

    def authorize(self,actor,household):
        if (actor,household) not in self.grants:raise Refused('OPERATIONS_ADMIN_DENIED')

    def submit(self,actor,household,body):
        self.authorize(actor,household)
        intent=Intent.model_validate(body)
        if intent.operation.value not in self.ops.supported_commands:
            raise Refused('UNSUPPORTED_OPERATION')
        stages=plan(intent.operation)
        if any(stage not in self.ops.supported_steps for stage in stages):
            raise Refused('UNENROLLED_OPERATION_STEP')
        if intent.operation in (Operation.UPDATE,Operation.UPGRADE,Operation.DEPLOY,Operation.DOWNLOAD,Operation.ROLLBACK) and not intent.manifest_sha256:
            raise Refused('BOUND_MANIFEST_REQUIRED')
        self.ops.validate_intent(intent) # enrolled target/rollback receipt; never trust browser digest alone.
        value=intent.model_dump(mode='json')
        digest=hashlib.sha256(canonical({'actor':actor,'household':household,'intent':value})).hexdigest()
        ident,replay=self.store.admit(actor,household,value,digest)
        return {'job_id':ident,'replayed':replay,'status':self.store.read(ident)['status']}

    def public_job(self,actor,household,ident):
        self.authorize(actor,household);r=self.store.read(ident)
        if r['actor']!=actor or r['household']!=household:raise Refused('OPERATION_NOT_FOUND')
        stages=plan(Operation(r['intent']['operation']))
        return {'job_id':r['id'],'status':r['status'],'phase':r['phase'],'total_phases':len(stages),
            'error':r['error'],'operation':r['intent']['operation'],'events':r['events'],
            'automatic_rollback':r['status'] in ('ROLLED_BACK','ROLLBACK_FAILED')}

    def proof(self,value):
        result=Proof.model_validate(value)
        return result.model_dump()

    def status(self,actor,household):
        self.authorize(actor,household)
        value=self.ops.status()
        ident=self.store.live()
        current=None
        if ident:
            row=self.store.read(ident)
            if row['actor']==actor and row['household']==household:
                current=self.public_job(actor,household,ident)
        return {**value,'operations_agent':'ONLINE','supported_commands':sorted(self.ops.supported_commands),
            'current_job':current,
            'history':self.store.history(actor=actor,household=household),'normal_user_shell_required':False,
            'break_glass_only':True,'business_schema':14}

    def rollback(self,ident,context,reason):
        # Intent authorized automatic recovery before maintenance. Never restore
        # business DB over current data: enlisted rollback restores app/config.
        self.store.event(ident,'rollback','STARTED',status='RECOVERY_REQUIRED',error=reason)
        try:
            for stage in ('rollback','health-check','integrity-check'):
                p=self.proof(self.ops.execute(stage,context))
                if p['result']!='PASS':raise Refused('ACTUAL_ROLLBACK_EVIDENCE_REQUIRED')
                self.store.event(ident,stage,'PASS',p)
            self.store.event(ident,'automatic-rollback','PASS',status='ROLLED_BACK',mutating=0)
        except Exception:
            self.store.event(ident,'automatic-rollback','FAIL',status='ROLLBACK_FAILED',error='ROLLBACK_REQUIRES_BREAK_GLASS')

    def run(self,ident):
        with self.store.execution_lease():return self._run_locked(ident)

    def _run_locked(self,ident):
        r=self.store.read(ident)
        if r['status'] in TERMINAL:return
        context={'job_id':ident,'intent':r['intent'],'actor':r['actor'],'household':r['household']}
        stages=plan(Operation(r['intent']['operation']))
        # Never repeat a possibly half-completed maintenance/deploy/migration.
        # Interruption after writer fencing is rollback-first, not optimistic retry.
        if r['mutating']:
            self.rollback(ident,context,'INTERRUPTED_MUTATION');return
        self.store.event(ident,'execution','STARTED',status='RUNNING')
        try:
            for index in range(r['phase'],len(stages)):
                stage=stages[index]
                dangerous=stage in MUTATING_STEPS
                self.store.event(ident,stage,'STARTED',mutating=1 if dangerous or self.store.read(ident)['mutating'] else 0)
                evidence=self.proof(self.ops.execute(stage,context))
                if stage!='migration' and evidence['result']!='PASS':
                    raise Refused('ACTUAL_STEP_EVIDENCE_REQUIRED')
                self.store.event(ident,stage,'PASS',evidence,phase=index+1,
                    mutating=1 if dangerous or self.store.read(ident)['mutating'] else 0)
            self.store.event(ident,'execution','PASS',status='PASS',mutating=0,error=None)
        except Exception as e:
            current=self.store.read(ident)
            code=e.code if isinstance(e,Refused) else 'UNCLASSIFIED_OPERATION_FAILURE'
            if current['mutating']:self.rollback(ident,context,code)
            else:self.store.event(ident,'execution','BLOCKED',status='BLOCKED',error=code)

    def recover(self):
        ident=self.store.live()
        if ident:self.run(ident)
