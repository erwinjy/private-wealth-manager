"""Authenticated, hash-bound RD onboarding using the existing evidence/core bridge.

Origin knowledge remains append-only transfer provenance. NAS recording time is
explicit and new: importing a local history must not pretend NAS knew it earlier.
No core models, ledger rules, migrations or account-maintenance rules are changed.
"""
import csv
import hashlib
import io
import json
from pathlib import Path
import tempfile

from sqlalchemy import func, select, text
from src.application.services.client_accounts import digest
from src.application.services.client_first_member import ClientFirstMemberService
from src.application.services.client_transactions import confirmed_transaction
from src.application.services.s10_services import _instant, _key, _required
from src.models.entities import AuditLog, RDSourceCandidate, RDSourceTimeZoneConfirmation, RawEventEvidence, StatementSourceEvidence
from src.real_data.confirmed_import import RDSourceEvidenceImporter
from src.real_data.confirmed_bridge import RDConfirmedFactService, RULE

MAX_BUNDLE_BYTES = 8 * 1024 * 1024
MAX_ROWS = 10000

def sha(value):
    return hashlib.sha256(value).hexdigest().upper()

def exact_keys(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError('INVALID_RD_PACKAGE_CONTRACT')

class ClientRDTransferService:
    def __init__(self, db):
        self.db = db

    def normalized(self, identity, intent):
        if not isinstance(identity, dict) or any(not identity.get(k) for k in ('household_id', 'financial_scope', 'user_id')):
            raise LookupError('authenticated household required')
        encoded = intent['bundle_json'].encode('utf-8')
        if not 0 < len(encoded) <= MAX_BUNDLE_BYTES or sha(encoded) != intent['expected_bundle_sha256'].upper():
            raise ValueError('RD_PACKAGE_HASH_OR_SIZE_MISMATCH')
        package = json.loads(encoded)
        exact_keys(package, ('format','target_binding','source_csv','source_sha256','decision_sha256','account_proposals',
                             'relationship_flags','date_resolutions','timezone','origin'))
        if package['format'] != 'PWOS_RD_TRANSFER_V1':
            raise ValueError('UNSUPPORTED_RD_PACKAGE_VERSION')
        if package['target_binding'] != digest([identity['household_id'],identity['financial_scope']]):
            raise LookupError('transfer package is outside authenticated household')
        source = package['source_csv'].encode('utf-8')
        if sha(source) != package['source_sha256'].upper():
            raise ValueError('RD_SOURCE_HASH_MISMATCH')
        for field in ('source_sha256', 'decision_sha256'):
            value = package[field]
            if not isinstance(value, str) or len(value) != 64 or any(c not in '0123456789abcdefABCDEF' for c in value):
                raise ValueError('INVALID_SOURCE_OR_DECISION_HASH')
        rows = list(csv.DictReader(io.StringIO(package['source_csv'].removeprefix('\ufeff'))))
        if not 0 < len(rows) <= MAX_ROWS:
            raise ValueError('RD_SOURCE_ROW_BOUND_REQUIRED')
        proposals = package['account_proposals']
        if not isinstance(proposals, list) or not 0 < len(proposals) <= 50:
            raise ValueError('BOUNDED_RD_ACCOUNT_SET_REQUIRED')
        for item in proposals:
            exact_keys(item, ('source_alias','proposed_account_type'))
        aliases = [p['source_alias'] for p in proposals]
        if len(set(aliases)) != len(aliases) or set(aliases) != {r['account_alias'] for r in rows}:
            raise ValueError('RD_ACCOUNT_ALIAS_IDENTITY_MISMATCH')
        for field in ('relationship_flags','date_resolutions'):
            if not isinstance(package[field], dict) or len(package[field]) > MAX_ROWS:
                raise ValueError('INVALID_RECONCILIATION_MAP')
            for key, value in package[field].items():
                if not isinstance(key, str) or not key.isdigit() or not 2 <= int(key) <= len(rows)+1:
                    raise ValueError('INVALID_RECONCILIATION_ROW')
                if not isinstance(value, list) or any(not isinstance(x,str) for x in value):
                    raise ValueError('INVALID_RECONCILIATION_EVIDENCE')
                if field == 'date_resolutions' and (len(value) != 2 or value[1] != 'DAY'):
                    raise ValueError('INVALID_DATE_RESOLUTION')
        zone = package['timezone']
        exact_keys(zone, ('confirmation_sha256','timezone_name','local_event_count','origin_recorded_at','evidence_reference'))
        if zone['timezone_name'] != 'Asia/Shanghai' or type(zone['local_event_count']) is not int or not 0 < zone['local_event_count'] <= len(rows):
            raise ValueError('UNSUPPORTED_TIMEZONE_CONFIRMATION')
        origin = package['origin']
        exact_keys(origin, ('scope','source_recorded_at','confirmed_history'))
        if not isinstance(origin['confirmed_history'], list) or len(origin['confirmed_history']) > 1:
            raise ValueError('ONLY_NARROW_AUDITED_HISTORY_SUPPORTED')
        recorded = _instant(intent['recorded_at'], 'recorded_at')
        from datetime import datetime
        for stamp in (origin['source_recorded_at'], zone['origin_recorded_at']):
            if datetime.fromisoformat(_instant(stamp,'origin time')) > datetime.fromisoformat(recorded):
                raise ValueError('FUTURE_ORIGIN_KNOWLEDGE_REJECTED')
        for history in origin['confirmed_history']:
            exact_keys(history, ('source_row_fingerprint','effective_at','recorded_at','knowledge_as_of',
                                 'economic_event_type','rule','origin_bridge_sha256','actor','reason'))
            if history['economic_event_type'] != 'INCOME' or history['rule'] != RULE:
                raise ValueError('UNSUPPORTED_ORIGIN_ACCOUNTING_SEMANTICS')
            old_recorded = _instant(history['recorded_at'],'origin recorded_at')
            if old_recorded != _instant(history['knowledge_as_of'],'origin knowledge_as_of'):
                raise ValueError('ORIGIN_TIME_CONTRADICTION')
            if datetime.fromisoformat(old_recorded) > datetime.fromisoformat(recorded):
                raise ValueError('FUTURE_ORIGIN_KNOWLEDGE_REJECTED')
            _instant(history['effective_at'],'origin effective_at')
            for key in ('actor','reason','origin_bridge_sha256','source_row_fingerprint'):
                _required(history[key],key)
        value = {'household_id':identity['household_id'],'scope':identity['financial_scope'],
                 'actor':str(identity['user_id']),'reason':_required(intent['reason'],'reason'),
                 'source_reference':_required(intent['source_reference'],'source_reference'),
                 'recorded_at':recorded,'idempotency_key':_key(intent['idempotency_key'],'idempotency_key'),
                 'bundle_sha256':sha(encoded),'source_sha256':package['source_sha256'].upper(),
                 'decision_sha256':package['decision_sha256'].upper(),
                 'confirm_existing_fact':intent['confirm_existing_fact']}
        if type(value['confirm_existing_fact']) is not bool:
            raise ValueError('EXPLICIT_HISTORY_SELECTION_REQUIRED')
        # import_run_id is operational metadata, not replay identity.
        _key(intent['import_run_id'], 'import_run_id')
        return package, value, digest(value), len(rows)

    def guard(self, session, identity):
        ClientFirstMemberService.binding(session, identity)
        if session.scalar(text('SELECT MAX(version) FROM rd_extension_migrations')) != 3:
            raise ValueError('RD_OPERATIONAL_EXTENSION_REQUIRED')

    def context(self, *, identity):
        if not isinstance(identity,dict) or any(not identity.get(k) for k in ('household_id','financial_scope','user_id')):
            raise LookupError('authenticated household required')
        with self.db.session() as session:
            ClientFirstMemberService.binding(session,identity)
        return {'target_binding':digest([identity['household_id'],identity['financial_scope']]),
                'format':'PWOS_RD_TRANSFER_V1','ownership':'HOUSEHOLD_NOT_ERWIN_PERSONAL'}

    def preview(self, *, identity, intent):
        package, value, fingerprint, count = self.normalized(identity, intent)
        with self.db.session() as session:
            self.guard(session,identity)
        return {'fingerprint':fingerprint,'bundle_sha256':value['bundle_sha256'],
                'source_rows':count,'account_aliases':len(package['account_proposals']),
                'existing_fact_count':len(package['origin']['confirmed_history']),
                'financial_facts_to_confirm':len(package['origin']['confirmed_history']) if value['confirm_existing_fact'] else 0,
                'ownership':'HOUSEHOLD_NOT_ERWIN_PERSONAL','status':'REVIEW_REQUIRED',
                'writes_database':False,'auto_posted':False,
                'knowledge_policy':'ORIGIN_PRESERVED_IN_AUDIT_NAS_KNOWLEDGE_AT_CURRENT_CONFIRMATION'}

    def confirm(self, *, identity, intent, fingerprint, explicit_confirmation, confirm_household_ownership):
        package, value, expected, count = self.normalized(identity,intent)
        if explicit_confirmation is not True or confirm_household_ownership is not True or fingerprint != expected:
            raise ValueError('EXPLICIT_MATCHING_RD_CONFIRMATION_REQUIRED')
        action = 'CLIENT_RD_TRANSFER:' + digest([value['household_id'],value['idempotency_key']])
        with confirmed_transaction(self.db) as session:
            ClientFirstMemberService.binding(session,identity,lock=True)
            self.guard(session,identity)
            prior = session.scalar(select(AuditLog).where(AuditLog.action==action).limit(1))
            if prior is not None:
                proof=json.loads(prior.payload)
                if proof['intent'] != value or proof['fingerprint'] != expected:
                    raise ValueError('IDEMPOTENCY_CONFLICT')
                return {**proof['result'],'replayed':True}
            if session.scalar(select(StatementSourceEvidence.id).where(
                    StatementSourceEvidence.scope==value['scope'],
                    StatementSourceEvidence.source_file_sha256==value['source_sha256']).limit(1)):
                raise ValueError('EXISTING_SOURCE_REQUIRES_ORIGINAL_TRANSFER_REQUEST')
            importer=RDSourceEvidenceImporter(self.db,authorized_scope=value['scope'])
            # No caller-supplied path and no persistent preview cache. CSV bytes are
            # preserved by the existing RawEventEvidence/source provenance contract.
            root=Path(self.db.storage_root)
            with tempfile.TemporaryDirectory(prefix='rd-transfer-',dir=root) as folder:
                source=Path(folder)/'rd_source.csv'
                source.write_text(package['source_csv'],encoding='utf-8',newline='')
                imported=importer.import_source(source,scope=value['scope'],expected_source_sha256=value['source_sha256'],
                    decision_sha256=value['decision_sha256'],account_proposals=package['account_proposals'],
                    relationship_flags={int(k):set(v) for k,v in package['relationship_flags'].items()},
                    date_resolutions={int(k):tuple(v) for k,v in package['date_resolutions'].items()},
                    recorded_at=value['recorded_at'],import_run_id=intent['import_run_id'],household_decision_confirmed=True)
            zone=package['timezone']
            importer.confirm_source_timezone(scope=value['scope'],source_file_sha256=value['source_sha256'],
                confirmation_sha256=zone['confirmation_sha256'],timezone_name=zone['timezone_name'],
                expected_local_event_count=zone['local_event_count'],actor=value['actor'],
                evidence_reference=value['source_reference'],recorded_at=value['recorded_at'])
            session.flush()
            mapped=[]
            if value['confirm_existing_fact']:
                for origin in package['origin']['confirmed_history']:
                    matches=session.scalars(select(RDSourceCandidate).join(RawEventEvidence,
                        RDSourceCandidate.raw_event_id==RawEventEvidence.id).where(
                        RDSourceCandidate.scope==value['scope'],RawEventEvidence.source_evidence_id==imported['source_evidence_id'],
                        RDSourceCandidate.source_row_fingerprint==origin['source_row_fingerprint']).limit(2)).all()
                    if len(matches)!=1:raise ValueError('ORIGIN_EVENT_IDENTITY_NOT_UNIQUE')
                    candidate=matches[0]
                    effective=importer.resolve_local_candidate_time(candidate.id,knowledge_as_of=value['recorded_at'])
                    if effective is None or _instant(effective,'effective') != _instant(origin['effective_at'],'origin effective'):
                        raise ValueError('ORIGIN_EFFECTIVE_TIME_MISMATCH')
                    raw=session.get(RawEventEvidence,candidate.raw_event_id)
                    tz=session.scalar(select(RDSourceTimeZoneConfirmation).where(
                        RDSourceTimeZoneConfirmation.scope==value['scope'],
                        RDSourceTimeZoneConfirmation.source_file_sha256==value['source_sha256']).limit(1))
                    result=RDConfirmedFactService(self.db,authorized_scope=value['scope']).confirm_bank_interest_income(
                        candidate.id,scope=value['scope'],evidence_set={'source_evidence_id':imported['source_evidence_id'],
                            'raw_event_ids':[raw.id],'timezone_confirmation_id':tz.id,'confirmation_reference':value['source_reference']},
                        actor=value['actor'],reason=value['reason'],rule=RULE,recorded_at=value['recorded_at'],
                        knowledge_as_of=value['recorded_at'],idempotency_key='rd-transfer-fact:'+digest([value['household_id'],
                            value['bundle_sha256'],origin['source_row_fingerprint']]),explicitly_confirmed=True)
                    mapped.append({'origin':origin,'nas':result})
            result={'source_evidence_id':imported['source_evidence_id'],'source_rows':count,
                    'account_aliases':len(package['account_proposals']),'confirmed_facts':len(mapped),
                    'status':'RD_ONBOARDING_CONFIRMED','replayed':False,'auto_posted':False,
                    'balance_quality':'REVIEW_REQUIRED','ownership':'HOUSEHOLD_NOT_ERWIN_PERSONAL'}
            session.add(AuditLog(action=action,payload=json.dumps({'intent':value,'fingerprint':expected,
                'origin':package['origin'],'origin_timezone':zone,'bridge_mapping':mapped,
                'nas_received_at':value['recorded_at'],'original_import_run_id':intent['import_run_id'],'result':result},
                sort_keys=True,ensure_ascii=False)))
            return result
