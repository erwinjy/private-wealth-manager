"""Explicit initial household declaration, using existing Person/evidence/audit.

Never infers a user is a financial counterparty and never posts accounting.
The binding row serializes PostgreSQL confirms; the existing unique relation
key also prevents a second initial position and rolls back competing inserts.
"""
import hashlib
import json
from datetime import datetime
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from src.application.services.s10_services import _instant, _key, _required
from src.infrastructure.s06.models import HouseholdScopeBinding
from src.models.entities import AuditLog, HouseholdRelationshipEvidence, Person


class ClientFirstMemberService:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def normalized(identity, intent):
        if not isinstance(identity, dict) or any(not identity.get(k) for k in ('household_id','financial_scope','user_id')):
            raise LookupError('authenticated household and actor required')
        value = {'code':_key(intent['code'],'code'),
                 'display_name':_required(intent['display_name'],'display_name'),
                 'source_reference':_required(intent['source_reference'],'source_reference'),
                 'reason':_required(intent['reason'],'reason'),
                 'effective_at':_instant(intent['effective_at'],'effective_at'),
                 'recorded_at':_instant(intent['recorded_at'],'recorded_at'),
                 'idempotency_key':_key(intent['idempotency_key'],'idempotency_key'),
                 'household_id':identity['household_id'], 'scope':identity['financial_scope'],
                 'actor':identity['user_id'], 'evidence_quality':'MANUAL_CONFIRMED',
                 'relation_type':'SELF', 'is_financial_truth':False}
        if datetime.fromisoformat(value['effective_at']) > datetime.fromisoformat(value['recorded_at']):
            raise ValueError('initial member effective time cannot follow confirmation time')
        fingerprint=hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
        return value,fingerprint

    @staticmethod
    def binding(session, identity, *, lock=False):
        query=select(HouseholdScopeBinding).where(HouseholdScopeBinding.household_id==identity['household_id']).limit(1)
        if lock:query=query.with_for_update()
        row=session.scalar(query)
        if row is None or row.financial_scope!=identity['financial_scope']:
            raise LookupError('household binding unavailable')

    @staticmethod
    def audit_action(scope):
        return 'CLIENT_FIRST_MEMBER_CONFIRMED:'+hashlib.sha256(scope.encode()).hexdigest()

    def preview(self, *, identity, intent):
        value,fingerprint=self.normalized(identity,intent)
        with self.db.session() as session:
            self.binding(session,identity)
            if session.scalar(select(Person.id).where(Person.scope==value['scope']).limit(1)) is not None:
                raise ValueError('HOUSEHOLD_ALREADY_HAS_PERSON_RECORDS')
        return {'fingerprint':fingerprint,'code':value['code'],'display_name':value['display_name'],
                'effective_at':value['effective_at'],'recorded_at':value['recorded_at'],
                'evidence_quality':'MANUAL_CONFIRMED','is_financial_truth':False}

    def confirm(self, *, identity, intent, fingerprint, explicit_confirmation):
        value,expected=self.normalized(identity,intent)
        if explicit_confirmation is not True or fingerprint!=expected:
            raise ValueError('EXPLICIT_MATCHING_PREVIEW_CONFIRMATION_REQUIRED')
        try:
            with self.db.atomic() as session:
                self.binding(session,identity,lock=True)
                audits=session.scalars(select(AuditLog).where(AuditLog.action==self.audit_action(value['scope'])).order_by(AuditLog.id).limit(2)).all()
                relation=session.scalar(select(HouseholdRelationshipEvidence).where(
                    HouseholdRelationshipEvidence.scope==value['scope'],
                    HouseholdRelationshipEvidence.relation_key=='client:first-member').limit(1))
                if audits:
                    if len(audits)!=1 or relation is None:raise ValueError('INITIAL_MEMBER_HISTORY_CONTRADICTION')
                    proof=json.loads(audits[0].payload)
                    if proof.get('intent')!=value or proof.get('fingerprint')!=expected:
                        raise ValueError('IDEMPOTENCY_CONFLICT')
                    person=session.scalar(select(Person).where(Person.id==relation.person_id,Person.scope==value['scope']).limit(1))
                    if (person is None or not person.active or person.code!=value['code']
                        or person.display_name!=value['display_name'] or relation.related_person_id!=person.id
                        or relation.relation_type!='SELF' or proof.get('person_id')!=person.id
                        or person.kind!='HOUSEHOLD_MEMBER' or relation.beneficiary
                        or relation.source_reference!=value['source_reference']
                        or relation.evidence_quality!='MANUAL_CONFIRMED'
                        or relation.effective_at!=value['effective_at']
                        or relation.recorded_at!=value['recorded_at']
                        or proof.get('relationship_id')!=relation.id):
                        raise ValueError('INITIAL_MEMBER_HISTORY_CONTRADICTION')
                    return {'person_id':person.id,'relationship_id':relation.id,'audit_id':audits[0].id,
                            'scope':value['scope'],'evidence_quality':'MANUAL_CONFIRMED',
                            'is_financial_truth':False,'replayed':True}
                if relation is not None or session.scalar(select(Person.id).where(Person.scope==value['scope']).limit(1)) is not None:
                    raise ValueError('HOUSEHOLD_ALREADY_HAS_PERSON_RECORDS')
                person=Person(scope=value['scope'],code=value['code'],display_name=value['display_name'],kind='HOUSEHOLD_MEMBER',active=True)
                session.add(person);session.flush()
                relation=HouseholdRelationshipEvidence(scope=value['scope'],relation_key='client:first-member',
                    person_id=person.id,related_person_id=person.id,relation_type='SELF',beneficiary=False,
                    source_reference=value['source_reference'],evidence_quality='MANUAL_CONFIRMED',
                    effective_at=value['effective_at'],recorded_at=value['recorded_at'])
                session.add(relation);session.flush()
                audit=AuditLog(action=self.audit_action(value['scope']),payload=json.dumps({
                    'intent':value,'fingerprint':expected,'person_id':person.id,'relationship_id':relation.id},
                    sort_keys=True,ensure_ascii=False))
                session.add(audit);session.flush()
                return {'person_id':person.id,'relationship_id':relation.id,'audit_id':audit.id,
                        'scope':value['scope'],'evidence_quality':'MANUAL_CONFIRMED',
                        'is_financial_truth':False,'replayed':False}
        except IntegrityError as exc:
            # Transaction rollback includes the transient Person; never repair on read.
            raise ValueError('CONCURRENT_INITIAL_MEMBER_CONFIRMATION_REQUIRES_REVIEW') from exc
