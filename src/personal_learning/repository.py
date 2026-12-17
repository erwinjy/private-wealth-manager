"""Only operational preference events; no financial models or truth calculations."""
import json
from sqlalchemy import Table,Column,MetaData,Integer,Text,select,insert
from src.api.errors import review_required,not_found,validation

metadata=MetaData()
events=Table('s14_learning_events',metadata,
    Column('id',Integer,primary_key=True),
    *[Column(n,Text) for n in ('scope','owner','kind','preference_key','preference_value')],
    Column('parent_id',Integer),
    *[Column(n,Text) for n in ('observation_identity','source_reference','effective_at','recorded_at','created_at','idempotency_key','request_hash','payload_json')])

def decode(row):
    if row is None:return None
    result=dict(row);result['payload']=json.loads(result.pop('payload_json'));return result

class LearningRepository:
    def get(self,s,scope,owner,event_id):
        if type(event_id) is not int or event_id<=0:raise validation('Strict positive learning event id required')
        row=s.execute(select(events).where(events.c.id==event_id,events.c.scope==scope,events.c.owner==owner).limit(1)).mappings().first()
        if row is None:raise not_found('Learning event unavailable')
        return decode(row)

    def replay(self,s,scope,owner,key):
        return decode(s.execute(select(events).where(events.c.scope==scope,events.c.owner==owner,events.c.idempotency_key==key).limit(1)).mappings().first())

    def history(self,s,scope,owner,key,economic,knowledge,kinds=None):
        query=select(events).where(events.c.scope==scope,events.c.owner==owner,
            events.c.preference_key==key,events.c.effective_at<=economic,events.c.recorded_at<=knowledge)
        if kinds:query=query.where(events.c.kind.in_(kinds))
        rows=s.execute(query.order_by(events.c.recorded_at,events.c.id).limit(201)).mappings().all()
        if len(rows)>200:raise review_required('LEARNING_HISTORY_READ_BUDGET_EXCEEDED')
        return [decode(row) for row in rows]

    def append(self,s,values):
        result=s.execute(insert(events).values(**values).returning(events.c.id))
        return self.get(s,values['scope'],values['owner'],result.scalar_one())
