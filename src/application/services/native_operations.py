"""S06-authorized app boundary; grants and IPC come from local enrollment."""
import re
from src.operations.contracts import Intent,Refused


class NativeOperationsService:
    def __init__(self,client=None,admin_grants=()):
        self.client=client
        self.grants=frozenset(tuple(x) for x in admin_grants)

    def identity(self,identity):
        if not isinstance(identity,dict) or not all(identity.get(k) for k in ('user_id','household_id')):
            raise Refused('OPERATIONS_AUTHENTICATION_REQUIRED')
        return identity['user_id'],identity['household_id']

    def authorized(self,identity):
        actor,household=self.identity(identity)
        if (actor,household) not in self.grants:raise Refused('OPERATIONS_ADMIN_DENIED')
        if self.client is None:raise Refused('OPERATIONS_AGENT_NOT_ENROLLED')
        return actor,household

    def status(self,identity,current_version):
        actor,household=self.identity(identity)
        if self.client is None or (actor,household) not in self.grants:
            return {'current_version':current_version,'operations_agent':'NOT_CONFIGURED',
                'nas_status':'UNVERIFIED','can_operate':False,'supported_commands':[],
                'available_version':None,'last_backup':None,'last_restore_verification':None,
                'last_test_result':None,'health':'UNVERIFIED','current_job':None,'history':[],
                'normal_user_shell_required':False,'break_glass_only':True,'business_schema':14,
                'reason':'OPERATIONS_AGENT_NOT_ENROLLED' if self.client is None else 'OPERATIONS_ADMIN_DENIED'}
        try:
            value=self.client.request('status',actor,household)
            return {**value,'agent_version':value.get('current_version'),
                    'current_version':current_version,'can_operate':True,'reason':None}
        except Refused as e:
            return {'current_version':current_version,'operations_agent':'OFFLINE','nas_status':'UNVERIFIED',
                'can_operate':False,'supported_commands':[],'available_version':None,'last_backup':None,
                'last_restore_verification':None,'last_test_result':None,'health':'UNVERIFIED',
                'current_job':None,'history':[],'normal_user_shell_required':False,
                'break_glass_only':True,'business_schema':14,'reason':e.code}

    def submit(self,identity,body):
        actor,household=self.authorized(identity)
        intent=Intent.model_validate(body)
        return self.client.request('submit',actor,household,intent.model_dump(mode='json'))

    def job(self,identity,ident):
        actor,household=self.authorized(identity)
        if not re.fullmatch('[a-f0-9]{32}',ident):raise Refused('OPERATION_NOT_FOUND')
        return self.client.request('job',actor,household,{'job_id':ident})
