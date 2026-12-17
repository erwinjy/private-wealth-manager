"""Content-addressed evidence files. Store curated public evidence, never credentials."""
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit
from src.providers.contracts import utc
from src.providers.secrets import public_context
from src.services.general_ledger import canonical_json


class EvidenceStore:
    def __init__(self,root):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)

    def add(self,record):
        record=public_context(record)
        required={'source_url','published_at','available_at','title','summary','verified','collection'}
        if not required.issubset(record):raise ValueError('Evidence metadata incomplete')
        url=urlsplit(record['source_url'])
        if url.scheme!='https' or not url.hostname or url.username or url.password or url.query:
            raise ValueError('Use a public HTTPS evidence URL without credentials/query')
        if utc(record['published_at'])>utc(record['available_at']):raise ValueError('Invalid evidence times')
        if type(record['verified']) is not bool:raise ValueError('Explicit verification flag required')
        body=canonical_json(record);digest=hashlib.sha256(body.encode()).hexdigest();path=self.root/(digest+'.json')
        try:
            with path.open('x',encoding='utf-8') as file:file.write(body)
        except FileExistsError:
            if path.read_text(encoding='utf-8')!=body:raise ValueError('Evidence hash collision/corruption')
        return digest

    def retrieve(self,as_of,query='',collection=None):
        cutoff=utc(as_of);matches=[]
        for path in self.root.glob('*.json'):
            body=path.read_text(encoding='utf-8')
            if hashlib.sha256(body.encode()).hexdigest()!=path.stem:raise ValueError('Evidence integrity failure')
            row=json.loads(body)
            if utc(row['available_at'])>cutoff or utc(row['published_at'])>cutoff:continue
            if collection and row['collection']!=collection:continue
            if query and query.casefold() not in (row['title']+' '+row['summary']).casefold():continue
            matches.append(row|{'evidence_id':path.stem})
        return sorted(matches,key=lambda row:row['available_at'],reverse=True)
