import calendar
import hashlib
import json
from datetime import datetime
from sqlalchemy import select
from src.models.entities import DecisionRecord, DecisionEvent, AuditLog
from src.services.general_ledger import canonical_json
from src.providers.contracts import utc
from src.providers.secrets import public_context
from src.longterm.decision_engine import ACTIONS


def review_dates(as_of):
    """Calendar months with end-of-month clamping, not fixed 30-day approximations."""
    start=utc(as_of);result=[]
    for months in (1,3,6,12):
        absolute=start.year*12+start.month-1+months;year,month=divmod(absolute,12);month+=1
        result.append(start.replace(year=year,month=month,day=min(start.day,calendar.monthrange(year,month)[1])).isoformat())
    return result


class DecisionLog:
    def __init__(self,db):self.db=db

    def list_records(self):
        with self.db.session() as s:
            return [dict(id=row.id, as_of=row.as_of, **self.read(row.id)) for row in
                    s.scalars(select(DecisionRecord).order_by(DecisionRecord.id.desc()))]

    def freeze(self,as_of,proposal,context):
        if proposal.get('action') not in ACTIONS or proposal.get('status')!='PROPOSAL':raise ValueError('Validated proposal required')
        if utc(proposal['review_at'])<=utc(as_of):raise ValueError('Review must follow decision')
        body=canonical_json(public_context(dict(proposal=proposal,context=context,review_dates=review_dates(as_of))))
        with self.db.session() as s:
            row=DecisionRecord(as_of=utc(as_of).isoformat(),payload=body,digest=hashlib.sha256(body.encode()).hexdigest())
            s.add(row);s.flush();s.add(AuditLog(action='DECISION',payload=canonical_json({'decision_id':row.id,'operation':'FREEZE'})))
            return row.id

    def read(self,decision_id):
        with self.db.session() as s:
            row=s.get(DecisionRecord,decision_id)
            if not row or hashlib.sha256(row.payload.encode()).hexdigest()!=row.digest:raise ValueError('Decision integrity failure')
            return json.loads(row.payload)

    def record_feedback(self,decision_id,reason,*,accepted=False):
        # Acceptance records a preference; it never executes a transaction or rewrites a proposal.
        self.read(decision_id)
        if type(accepted) is not bool or not isinstance(reason, str) or not reason.strip():
            raise ValueError('Explicit feedback and nonempty reason required')
        with self.db.session() as s:
            s.add(DecisionEvent(decision_id=decision_id,kind='USER_FEEDBACK',payload=canonical_json({'accepted':bool(accepted),'reason':reason})))
            s.add(AuditLog(action='DECISION',payload=canonical_json({'decision_id':decision_id,'operation':'USER_FEEDBACK'})))

    def due(self,as_of):
        cutoff=utc(as_of);result=[]
        with self.db.session() as s:
            for row in s.scalars(select(DecisionRecord)):
                body=self.read(row.id)
                completed={json.loads(e.payload).get('scheduled_at') for e in s.scalars(select(DecisionEvent).where(
                    DecisionEvent.decision_id==row.id,DecisionEvent.kind=='OUTCOME_REVIEW'))}
                for scheduled in body['review_dates']:
                    if utc(scheduled)<=cutoff and scheduled not in completed:result.append((row.id,scheduled))
        return result

    def review(self,decision_id,scheduled_at,as_of,metrics):
        """Store computed review observations only after the scheduled date."""
        body=self.read(decision_id)
        if scheduled_at not in body['review_dates'] or utc(as_of)<utc(scheduled_at):raise ValueError('Review not due')
        required={'twr_difference','incremental_cost','drawdown_change','volatility_change','liquidity_change','ips_violation_change'}
        if set(metrics)!=required:raise ValueError('Complete review metrics required; None means UNKNOWN')
        from src.longterm.formulas import number
        metrics={k:str(number(v)) if v is not None else None for k,v in metrics.items()}
        payload=canonical_json(dict(scheduled_at=scheduled_at,as_of=utc(as_of).isoformat(),metrics=metrics))
        with self.db.session() as s:
            s.connection().exec_driver_sql('BEGIN IMMEDIATE')
            existing=s.scalars(select(DecisionEvent).where(DecisionEvent.decision_id==decision_id,
                DecisionEvent.kind=='OUTCOME_REVIEW')).all()
            for event in existing:
                if json.loads(event.payload)['scheduled_at']==scheduled_at:
                    if event.payload!=payload:raise ValueError('Review already recorded with different observations')
                    return event.id
            event=DecisionEvent(decision_id=decision_id,kind='OUTCOME_REVIEW',payload=payload)
            s.add(event);s.flush()
            s.add(AuditLog(action='DECISION',payload=canonical_json({'decision_id':decision_id,'operation':'OUTCOME_REVIEW','event_id':event.id})))
            return event.id
