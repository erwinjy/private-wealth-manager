"""Read-only OB projection of existing learning history, not a second learner."""
from datetime import datetime,timedelta
from decimal import Decimal
from collections import Counter
from sqlalchemy import select,func
from src.application.services.s14_services import S14ApplicationService,THRESHOLD
from src.personal_learning.repository import LearningRepository,events,decode
from src.personal_learning.contracts import timestamp,VALUES,confidence
from src.api.errors import review_required

STALE_DAYS=30
VIEW_KINDS={'EXPLICIT','PROMOTE','DISABLE'}

class RequestLearningRepository(LearningRepository):
    """One query per exact kind set; cache lives only during a single view."""
    def __init__(self):self.cache={}

    def history(self,s,scope,owner,key,economic,knowledge,kinds=None):
        kinds=frozenset(kinds or ())
        identity=(scope,owner,economic,knowledge,kinds)
        if identity not in self.cache:
            rank=func.row_number().over(partition_by=events.c.preference_key,
                order_by=(events.c.recorded_at,events.c.id)).label('history_rank')
            q=select(events,rank).where(events.c.scope==scope,events.c.owner==owner,
                events.c.preference_key.in_(tuple(VALUES)),events.c.effective_at<=economic,events.c.recorded_at<=knowledge)
            if kinds:q=q.where(events.c.kind.in_(kinds))
            ranked=q.subquery()
            rows=s.execute(select(ranked).where(ranked.c.history_rank<=201)
                .order_by(ranked.c.preference_key,ranked.c.recorded_at,ranked.c.id)
                .limit(len(VALUES)*201+1)).mappings().all()
            grouped={k:[] for k in VALUES}
            for raw in rows:
                row=dict(raw);row.pop('history_rank');grouped[row['preference_key']].append(decode(row))
            if len(rows)>len(VALUES)*201 or any(len(v)>200 for v in grouped.values()):
                raise review_required('LEARNING_HISTORY_READ_BUDGET_EXCEEDED')
            self.cache[identity]=grouped
        return self.cache[identity][key]

class OBApplicationService:
    def __init__(self,db):self.core=S14ApplicationService(db);self.db=db

    def preferences(self,*,scope,authorized_scope,actor,economic_as_of,knowledge_as_of,instructions=None):
        # A new per-request delegate keeps existing S14 precedence/validation exactly.
        delegate=object.__new__(S14ApplicationService);delegate.db=self.db;delegate.repo=RequestLearningRepository()
        result=delegate.view(scope=scope,authorized_scope=authorized_scope,actor=actor,
            economic_as_of=economic_as_of,knowledge_as_of=knowledge_as_of,instructions=instructions)
        economic=timestamp(economic_as_of);knowledge=timestamp(knowledge_as_of)
        scoped=delegate.scope(scope,authorized_scope,actor);alerts=[];accepted=[]
        with self.db.session() as s:
            for preference in result['preferences']:
                if preference['authority']!='EVALUATED_LEARNED_HINT':accepted.append(preference);continue
                history=delegate.repo.history(s,scoped,actor,preference['key'],economic,knowledge,VIEW_KINDS)
                original=next(r for r in history if r['id']==preference['event_id'])
                if datetime.fromisoformat(knowledge)-datetime.fromisoformat(original['recorded_at'])>timedelta(days=STALE_DAYS):
                    alerts.append({'key':preference['key'],'event_id':original['id'],'reason':'STALE_LEARNED_HINT'});continue
                observations=delegate.repo.history(s,scoped,actor,preference['key'],economic,knowledge,{'OBSERVE'})
                recent=[r for r in observations if r['recorded_at']>original['recorded_at']]
                if len(recent)>=3:
                    score=Decimal(confidence(sum(r['preference_value']==preference['value'] for r in recent),len(recent)))
                    if score<THRESHOLD:
                        alerts.append({'key':preference['key'],'event_id':original['id'],'reason':'LEARNING_DRIFT_REVIEW_REQUIRED'});continue
                accepted.append(preference)
        return {**result,'preferences':accepted,'alerts':alerts,'status':'REVIEW_REQUIRED' if alerts else 'AVAILABLE',
            'policy_version':'OB_PREFERENCE_SAFETY_V1','stale_after_days':STALE_DAYS}
