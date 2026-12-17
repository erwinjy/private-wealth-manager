"""Append-only provider evidence using the existing revision/audit tables."""
import hashlib
import json
from sqlalchemy import select
from src.models.entities import CoreRevision, AuditLog
from src.services.general_ledger import canonical_json
from src.providers.secrets import public_context
from src.providers.contracts import utc


class StrategicEvidenceStore:
    def __init__(self,db):self.db=db

    def append(self,symbol,metadata):
        if metadata.get('verified') is not True or not metadata.get('source'):
            raise ValueError('Verified source required')
        if utc(metadata['available_at'])>utc(metadata['valid_until']):raise ValueError('Evidence dates inconsistent')
        body=canonical_json(public_context(metadata));digest=hashlib.sha256(body.encode()).hexdigest()
        with self.db.session() as s:
            old=s.scalar(select(CoreRevision).where(CoreRevision.component=='STRATEGIC_EVIDENCE',
                CoreRevision.version==symbol,CoreRevision.digest==digest))
            if old:return old.id
            row=CoreRevision(component='STRATEGIC_EVIDENCE',version=symbol,payload=body,digest=digest)
            s.add(row);s.flush()
            s.add(AuditLog(action='SECURITY',payload=canonical_json(dict(operation='APPEND_STRATEGIC_EVIDENCE',revision_id=row.id,symbol=symbol))))
            return row.id

    def at(self,symbol,as_of):
        with self.db.session() as s:
            rows=s.scalars(select(CoreRevision).where(CoreRevision.component=='STRATEGIC_EVIDENCE',
                CoreRevision.version==symbol).order_by(CoreRevision.id.desc())).all()
            for row in rows:
                if hashlib.sha256(row.payload.encode()).hexdigest()!=row.digest:raise ValueError('Evidence integrity failure')
                data=json.loads(row.payload)
                if utc(data['available_at'])<=utc(as_of):return data
        return {}
