"""Durable, idempotent companion queue. Payloads contain normalized notifications only."""
import hashlib
import json
from datetime import datetime, timezone
from sqlalchemy import select
from src.models.entities import SyncQueueItem, AuditLog
from src.services.general_ledger import canonical_json


class OfflineSyncQueue:
    def __init__(self,db,pipeline):self.db=db;self.pipeline=pipeline

    def enqueue(self,device_id,client_event_id,payload):
        if not device_id or not client_event_id:raise ValueError('Device and client event identity required')
        allowed={'scope','provider','message_id','text','received_at'}
        if set(payload)!=allowed:raise ValueError('Unexpected companion payload fields')
        body=canonical_json(payload);digest=hashlib.sha256(body.encode()).hexdigest()
        with self.db.session() as s:
            old=s.scalar(select(SyncQueueItem).where(SyncQueueItem.device_id==device_id,SyncQueueItem.client_event_id==client_event_id))
            if old:
                if old.payload_hash!=digest:raise ValueError('Client event reused with changed payload')
                return old.id
            row=SyncQueueItem(device_id=device_id,client_event_id=client_event_id,payload=body,payload_hash=digest)
            s.add(row);s.flush();s.add(AuditLog(action='IMPORT',payload=canonical_json({'queue_id':row.id,'channel':'ANDROID_COMPANION'})));return row.id

    def process(self,limit=100):
        completed=[]
        with self.db.session() as s:
            ids=[row.id for row in s.scalars(select(SyncQueueItem).where(SyncQueueItem.status.in_(['PENDING','RETRY'])).order_by(SyncQueueItem.id).limit(limit))]
        for item_id in ids:
            try:
                with self.db.session() as s:row=s.get(SyncQueueItem,item_id);payload=json.loads(row.payload)
                result=self.pipeline.collect_message(**payload)
                with self.db.session() as s:
                    row=s.get(SyncQueueItem,item_id);row.status='PROCESSED';row.attempts+=1;row.last_error='';row.processed_at=datetime.now(timezone.utc).isoformat()
                completed.append(dict(queue_id=item_id,result=result))
            except Exception as exc:
                with self.db.session() as s:
                    row=s.get(SyncQueueItem,item_id);row.status='RETRY';row.attempts+=1;row.last_error=type(exc).__name__
        return completed
