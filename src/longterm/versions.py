"""Immutable configuration revisions; rollback activates a prior revision by audit event."""
import hashlib
import json
from sqlalchemy import select
from src.models.entities import CoreRevision, Setting, AuditLog
from src.services.general_ledger import canonical_json
from src.providers.secrets import public_context
from .ips import IPS
from .strategy_blueprint import validate_blueprint, serializable


class RevisionStore:
    def __init__(self,db):self.db=db

    def save_ips(self,values):
        profile=IPS.from_dict(values)
        if not profile.confirmed:raise ValueError('User must confirm IPS')
        return self.save('IPS',profile.version,values)

    def save_policy(self, values, blueprint):
        """Atomically append and activate a user-confirmed IPS/blueprint pair."""
        profile=IPS.from_dict(values)
        bp=validate_blueprint(blueprint)
        if not profile.confirmed:raise ValueError('User must confirm IPS')
        if profile.target_allocation!=bp['top_level']:raise ValueError('IPS/strategy mismatch')
        payload=serializable(bp);payload['version']=profile.version
        result={}
        with self.db.session() as s:
            for component,data in [('IPS',values),('STRATEGY_BLUEPRINT',payload)]:
                if component=='STRATEGY_BLUEPRINT':data['ips_revision_id']=result['IPS']
                body=canonical_json(public_context(data))
                row=CoreRevision(component=component,version=profile.version,payload=body,
                    digest=hashlib.sha256(body.encode()).hexdigest())
                s.add(row);s.flush();self._activate(s,row);result[component]=row.id
        return result

    def active_policy(self):
        ips=self.active('IPS');strategy=self.active('STRATEGY_BLUEPRINT')
        if not ips or not strategy or strategy['payload'].get('ips_revision_id')!=ips['id']:
            return None
        if validate_blueprint(strategy['payload'])['top_level']!=IPS.from_dict(ips['payload']).target_allocation:
            return None
        return dict(ips=ips,strategy=strategy)

    def rollback_policy(self,strategy_revision_id):
        """Restore a linked pair without editing either historical payload."""
        with self.db.session() as s:
            strategy=s.get(CoreRevision,strategy_revision_id)
            if not strategy or strategy.component!='STRATEGY_BLUEPRINT':raise ValueError('Strategy revision required')
            if hashlib.sha256(strategy.payload.encode()).hexdigest()!=strategy.digest:raise ValueError('Revision integrity failure')
            payload=json.loads(strategy.payload);ips=s.get(CoreRevision,payload.get('ips_revision_id'))
            if not ips or ips.component!='IPS':raise ValueError('No paired IPS revision')
            if hashlib.sha256(ips.payload.encode()).hexdigest()!=ips.digest:raise ValueError('Revision integrity failure')
            self._activate(s,ips);self._activate(s,strategy)

    def save_strategy(self,version,values):
        payload=serializable(values)
        payload['version']=str(version)
        return self.save('STRATEGY_BLUEPRINT',str(version),payload)

    def save(self,component,version,payload):
        if component not in {'IPS','STRATEGY_BLUEPRINT','RISK','POLICY','PROMPT','MODEL'}:raise ValueError('Unsupported component')
        if component=='IPS':
            if not IPS.from_dict(payload).confirmed:raise ValueError('Unconfirmed IPS')
        if component=='STRATEGY_BLUEPRINT':
            validate_blueprint(payload)
        body=canonical_json(public_context(payload)); digest=hashlib.sha256(body.encode()).hexdigest()
        with self.db.session() as s:
            row=CoreRevision(component=component,version=version,payload=body,digest=digest)
            s.add(row);s.flush()
            self._activate(s,row)
            return row.id

    def _activate(self,s,row):
        key='active_revision:'+row.component
        setting=s.get(Setting,key)
        if setting:setting.value=str(row.id)
        else:s.add(Setting(key=key,value=str(row.id)))
        s.add(AuditLog(action='SECURITY',payload=canonical_json(dict(component=row.component,revision_id=row.id,operation='ACTIVATE_REVISION'))))

    def rollback(self,component,revision_id):
        with self.db.session() as s:
            row=s.get(CoreRevision,revision_id)
            if not row or row.component!=component:raise ValueError('Revision/component mismatch')
            self._activate(s,row)

    def active(self,component):
        with self.db.session() as s:
            setting=s.get(Setting,'active_revision:'+component)
            if not setting:return None
            row=s.get(CoreRevision,int(setting.value))
            if hashlib.sha256(row.payload.encode()).hexdigest()!=row.digest:raise ValueError('Revision integrity failure')
            return dict(id=row.id,version=row.version,payload=json.loads(row.payload))
