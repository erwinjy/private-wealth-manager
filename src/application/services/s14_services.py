"""Learning is a dated, evaluated recommendation hint, never a financial fact."""
from collections import Counter
from decimal import Decimal
import json
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from src.api.errors import validation,not_found,conflict,review_required,idempotency_conflict
from src.ai_gateway.privacy import digest,dumps
from src.personal_learning.contracts import timestamp,preference,identity,confidence,technical_now,VALUES
from src.personal_learning.repository import LearningRepository
from src.personal_learning.migration import require_migrated
from src.models.entities import CorrectionEvent,CorrectionProposal,AuditLog

CANDIDATE='PrivateWealthManager-1.0-RC31'
MIN_TRAIN=3
MIN_HOLDOUT=3
THRESHOLD=Decimal('0.9')

class S14ApplicationService:
    def __init__(self,db):
        require_migrated(db.engine);self.db=db;self.repo=LearningRepository()

    @staticmethod
    def scope(requested,authorized,actor):
        if not authorized or requested not in {'personal',authorized}:raise not_found('Resource unavailable')
        try:identity(actor)
        except ValueError as e:raise validation(str(e)) from None
        return authorized

    def command(self,action,payload,*,authorized_scope,actor,idempotency_key):
        scope=self.scope(payload.get('scope','personal'),authorized_scope,actor)
        try:
            identity(idempotency_key)
            if len(idempotency_key)<8:raise ValueError('Idempotency key too short')
            if payload.get('confirmed') is not True:raise ValueError('Explicit user confirmation required')
            if not isinstance(payload.get('reason'),str) or not payload['reason'].strip():raise ValueError('Reason required')
            effective=timestamp(payload['effective_at']);recorded=timestamp(payload['recorded_at'])
            key=payload['preference_key'];identity(payload['source_reference'])
            if key not in VALUES:raise ValueError('Unsupported preference key')
        except (ValueError,KeyError,TypeError) as e:raise validation(str(e)) from None
        request_hash=digest({'action':action,'payload':payload,'scope':scope,'owner':actor})
        def replay(s):
            old=self.repo.replay(s,scope,actor,idempotency_key)
            if old is None:return None
            if old['request_hash']!=request_hash:raise idempotency_conflict('Learning key reused for different intent')
            return self.response(old,True)
        try:
            with self.db.atomic() as s:
                old=replay(s)
                if old is not None:return old
                value='';parent=None;observation=None;data={}
                if action in {'OBSERVE','EXPLICIT'}:
                    preference(key,payload['value']);value=payload['value']
                    source=payload['source_kind']
                    if source not in {'USER_FEEDBACK','CORE_CORRECTION'}:raise validation('Unsupported learning source')
                    if source=='CORE_CORRECTION':
                        event=s.scalar(select(CorrectionEvent).join(CorrectionProposal,CorrectionProposal.id==CorrectionEvent.proposal_id).where(
                            CorrectionEvent.id==payload['correction_event_id'],CorrectionProposal.scope==scope,
                            CorrectionEvent.actor==actor,CorrectionEvent.state=='APPLIED').limit(1))
                        if event is None:raise not_found('Confirmed own correction unavailable')
                        proposal=s.get(CorrectionProposal,event.proposal_id)
                        supported={'PROXY_PURCHASE':'PROXY','SPLIT_EXPENSE':'SPLIT','RECEIVABLE_SETTLEMENT':'RECEIVABLE_SETTLEMENT','REVERSAL':'REVERSAL','POSITION_REVERSAL':'REVERSAL'}
                        if key!='correction_habit' or supported.get(proposal.proposal_type)!=value:raise review_required('Correction does not support this learning label')
                        if timestamp(event.recorded_at)>recorded or timestamp(event.effective_at)>effective:raise validation('Future correction evidence unavailable')
                        observation=digest({'source':source,'event':event.id})
                    else:observation=digest({'source':source,'reference':payload['source_reference']})
                    if action=='EXPLICIT':observation=None
                    data={'source_kind':source,'correction_event_id':payload.get('correction_event_id'),'classification':'PREFERENCE_NOT_FINANCIAL_FACT'}
                elif action=='CANDIDATE':
                    train_e=timestamp(payload['training_economic_as_of']);train_k=timestamp(payload['training_knowledge_as_of'])
                    if train_e>effective or train_k>recorded:raise validation('Future training boundary')
                    samples=self.repo.history(s,scope,actor,key,train_e,train_k,{'OBSERVE'})
                    if len(samples)<MIN_TRAIN:raise review_required('Insufficient independent preference samples')
                    counts=Counter(row['preference_value'] for row in samples);value,count=counts.most_common(1)[0]
                    score=confidence(count,len(samples))
                    if Decimal(score)<THRESHOLD:raise review_required('Preference ambiguity requires user review')
                    data={'training_ids':[r['id'] for r in samples],'training_economic_as_of':train_e,'training_knowledge_as_of':train_k,
                        'confidence':score,'policy_version':'S14_EVAL_V1','classification':'UNPROMOTED_LEARNED_PREFERENCE'}
                elif action=='EVALUATION':
                    candidate=self.repo.get(s,scope,actor,payload['candidate_id']);parent=candidate['id'];value=candidate['preference_value']
                    if candidate['kind']!='CANDIDATE' or candidate['preference_key']!=key:raise validation('Exact candidate required')
                    if candidate['recorded_at']>recorded or candidate['effective_at']>effective:raise validation('Future candidate unavailable')
                    ids=payload['holdout_ids']
                    if not isinstance(ids,list) or not MIN_HOLDOUT<=len(ids)<=100 or any(type(x) is not int for x in ids) or len(ids)!=len(set(ids)):raise validation('Independent bounded holdout dataset required')
                    cases=[self.repo.get(s,scope,actor,i) for i in ids];training=candidate['payload']
                    for row in cases:
                        if row['kind']!='OBSERVE' or row['preference_key']!=key or row['id'] in training['training_ids']:raise validation('Holdout/training overlap or incompatible sample')
                        if row['effective_at']<=training['training_economic_as_of'] or row['recorded_at']<=training['training_knowledge_as_of']:raise validation('Holdout must follow training cutoffs')
                        if row['effective_at']>effective or row['recorded_at']>recorded:raise validation('Future evaluation sample unavailable')
                    accuracy=confidence(sum(r['preference_value']==value for r in cases),len(cases))
                    data={'holdout_ids':ids,'dataset_sha256':digest(cases),'accuracy':accuracy,'passed':Decimal(accuracy)>=THRESHOLD,
                          'confidence':training['confidence'],'policy_version':'S14_EVAL_V1','evaluation_economic_as_of':effective,'evaluation_knowledge_as_of':recorded}
                elif action=='PROMOTE':
                    evaluation=self.repo.get(s,scope,actor,payload['evaluation_id']);parent=evaluation['id'];value=evaluation['preference_value']
                    if evaluation['kind']!='EVALUATION' or evaluation['preference_key']!=key or evaluation['payload'].get('passed') is not True:raise review_required('Passing independent evaluation required')
                    if evaluation['effective_at']>effective or evaluation['recorded_at']>recorded:raise validation('Future evaluation cannot promote')
                    data={'confidence':evaluation['payload']['confidence'],'evaluation_id':evaluation['id'],'classification':'LEARNED_RECOMMENDATION_ONLY'}
                elif action=='DISABLE':data={'classification':'LEARNED_BEHAVIOR_DISABLED'}
                else:raise validation('Unsupported learning command')
                row=self.repo.append(s,{'scope':scope,'owner':actor,'kind':action,'preference_key':key,'preference_value':value,
                    'parent_id':parent,'observation_identity':observation,'source_reference':payload['source_reference'],'effective_at':effective,
                    'recorded_at':recorded,'created_at':technical_now(),'idempotency_key':idempotency_key,'request_hash':request_hash,'payload_json':dumps(data)})
                s.add(AuditLog(action='S14_LEARNING_'+action,payload=dumps({'scope_hash':digest(scope),'owner_hash':digest(actor),'event_id':row['id'],
                    'event_hash':request_hash,'effective_at':effective,'recorded_at':recorded,'reason_hash':digest(payload['reason']),'financial_writes':0})))
                return self.response(row,False)
        except IntegrityError:
            with self.db.session() as s:
                old=replay(s)
                if old is not None:return old
            raise conflict('Duplicate observation or concurrent learning conflict; no partial write') from None
        except (ValueError,KeyError,TypeError) as e:raise validation(str(e)) from None

    @staticmethod
    def response(row,replay):
        return {'event_id':row['id'],'kind':row['kind'],'preference_key':row['preference_key'],'value':row['preference_value'],
            'effective_at':row['effective_at'],'recorded_at':row['recorded_at'],'provenance':{'source_reference':row['source_reference'],'request_hash':row['request_hash'],'parent_id':row['parent_id']},
            'evaluation_passed':row['payload'].get('passed'),'confidence':row['payload'].get('confidence'),
            'classification':'PREFERENCE_NOT_FINANCIAL_FACT','financial_writes':0,'idempotent_replay':replay}

    def view(self,*,scope,authorized_scope,actor,economic_as_of,knowledge_as_of,instructions=None):
        scope=self.scope(scope,authorized_scope,actor)
        try:
            economic=timestamp(economic_as_of);knowledge=timestamp(knowledge_as_of)
            instructions=instructions or {}
            for key,value in instructions.items():preference(key,value)
        except (ValueError,TypeError) as e:raise validation(str(e)) from None
        results=[]
        with self.db.session() as s:
            for key in VALUES:
                history=self.repo.history(s,scope,actor,key,economic,knowledge,{'EXPLICIT','PROMOTE','DISABLE'})
                explicit=[r for r in history if r['kind']=='EXPLICIT'];learned=[r for r in history if r['kind'] in {'PROMOTE','DISABLE'}]
                chosen=explicit[-1] if explicit else (learned[-1] if learned else None)
                if key in instructions:results.append({'key':key,'value':instructions[key],'authority':'CURRENT_EXPLICIT_INSTRUCTION','confidence':'1','event_id':None,'provenance':None})
                elif chosen and chosen['kind']!='DISABLE':results.append({'key':key,'value':chosen['preference_value'],'authority':'EXPLICIT_USER' if chosen['kind']=='EXPLICIT' else 'EVALUATED_LEARNED_HINT',
                    'confidence':'1' if chosen['kind']=='EXPLICIT' else chosen['payload']['confidence'],'event_id':chosen['id'],'provenance':self.response(chosen,False)['provenance']})
        return {'classification':'PREFERENCE_NOT_FINANCIAL_FACT','preferences':results,'economic_as_of':economic,'knowledge_as_of':knowledge,
            'financial_writes':0,'ips_changed':False,'provider_live_claim':False}
