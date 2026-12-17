"""Platform-neutral verified storage and reversible configuration transitions."""
from dataclasses import dataclass,replace
from pathlib import Path
from typing import Protocol
from contextlib import contextmanager
import hashlib,json,os,shutil,uuid

DATA_DIRS=('postgres','data','imports','attachments','exports','cache','runtime')
BACKUP_DIRS=('database','config','evidence','release')
LOG_DIRS=('application','audit','deployment')

def is_link(path):
    path=Path(path)
    return path.is_symlink() or getattr(path,'is_junction',lambda:False)()

def digest(path):
    result=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):result.update(chunk)
    return result.hexdigest()

def checked_path(value,allowed):
    p=Path(value)
    if not p.is_absolute() or '..' in p.parts or p==Path(p.anchor):raise ValueError('Explicit non-root absolute path required')
    for item in (p,*p.parents):
        if is_link(item):raise ValueError('Symlink/junction path escape refused')
    p=p.resolve()
    if not any(p!=base and p.is_relative_to(base) for base in allowed):raise ValueError('Path outside explicit allowed roots')
    return p

def overlaps(a,b):return a==b or a.is_relative_to(b) or b.is_relative_to(a)

@dataclass(frozen=True)
class StorageConfig:
    data_root:Path
    backup_root:Path
    evidence_root:Path
    log_root:Path
    deployment_id:str
    revision:int=1

    @classmethod
    def validated(cls,values,*,allowed_roots,protected_roots=()):
        allowed=tuple(Path(p).resolve() for p in allowed_roots)
        if not allowed or any(is_link(p) for p in allowed_roots):raise ValueError('Explicit safe allowed roots required')
        paths=[checked_path(values[k],allowed) for k in ('data_root','backup_root','evidence_root','log_root')]
        protected=tuple(Path(p).resolve() for p in protected_roots)
        if any(overlaps(a,b) for i,a in enumerate(paths) for b in paths[i+1:]):raise ValueError('Storage roles must be separate directories')
        if any(overlaps(p,other) for p in paths for other in protected):raise ValueError('Production/protected path overlap refused')
        identity=values['deployment_id']
        if not isinstance(identity,str) or not identity or len(identity)>64 or not all(c.isalnum() or c in '_-' for c in identity):raise ValueError('Stable deployment identity required')
        revision=values.get('revision',1)
        if type(revision) is not int or revision<1:raise ValueError('Positive strict config revision required')
        return cls(*paths,identity,revision)

    def public(self):
        return {**{k:str(getattr(self,k)) for k in ('data_root','backup_root','evidence_root','log_root')},
                'deployment_id':self.deployment_id,'revision':self.revision}

    @classmethod
    def from_environment(cls,values,*,deployment_id,allowed_roots,protected_roots=()):
        """Formal portable deployment config; no implicit host-specific defaults."""
        fields={'data_root':'PWOS_DATA_ROOT','backup_root':'PWOS_BACKUP_ROOT',
                'evidence_root':'PWOS_EVIDENCE_ROOT','log_root':'PWOS_LOG_ROOT'}
        if any(not values.get(v) for v in fields.values()):raise ValueError('All four explicit storage roots required')
        return cls.validated({**{k:values[v] for k,v in fields.items()},'deployment_id':deployment_id},
            allowed_roots=allowed_roots,protected_roots=protected_roots)

def atomic_json(path,value):
    path=Path(path)
    if is_link(path):raise ValueError('Config link refused')
    temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.new')
    raw=json.dumps(value,sort_keys=True,indent=2).encode()
    try:
        fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'wb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.replace(temp,path)
        if hasattr(os,'O_DIRECTORY'):
            fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(fd)
            finally:os.close(fd)
    finally:
        if temp.exists():temp.unlink()

def initialize(config,*,minimum_free_bytes=1024*1024*1024):
    """Initialize owned empty roots only; failure removes only our empty directories."""
    created=[]
    try:
        roles=((config.data_root,DATA_DIRS),(config.backup_root,BACKUP_DIRS),(config.evidence_root,()),(config.log_root,LOG_DIRS))
        for root,children in roles:
            if any(is_link(p) for p in (root,*root.parents)):raise ValueError('Storage path changed to link')
            marker=root/'.pwos-storage-owner.json'
            if is_link(marker):raise ValueError('Storage marker link refused')
            if root.exists():
                if not marker.is_file() or json.loads(marker.read_text())['deployment_id']!=config.deployment_id:
                    raise ValueError('Existing unowned storage refused')
            else:root.mkdir(parents=True,mode=0o700);created.append(root)
            if shutil.disk_usage(root).free<minimum_free_bytes:raise ValueError('Insufficient storage space')
            probe=root/('.probe-'+uuid.uuid4().hex)
            with probe.open('xb') as stream:stream.write(b'PWOS-storage-probe');stream.flush();os.fsync(stream.fileno())
            if probe.read_bytes()!=b'PWOS-storage-probe':raise ValueError('Filesystem verification failed')
            probe.unlink()
            for name in children:
                p=root/name
                if is_link(p):raise ValueError('Symlink/junction storage child refused')
                if not p.exists():p.mkdir(mode=0o700);created.append(p)
            if not marker.exists():atomic_json(marker,{'deployment_id':config.deployment_id,'format':'PWOS_STORAGE_V1'})
        return {'result':'PASS','config':config.public()}
    except BaseException:
        # Never delete user content or a last valid data copy.
        for p in reversed(created):
            marker=p/'.pwos-storage-owner.json'
            if marker.is_file():marker.unlink()
            try:p.rmdir()
            except OSError:pass
        raise

def file_manifest(root):
    root=Path(root);result=[]
    if is_link(root):raise ValueError('Manifest link root refused')
    for path in sorted(root.rglob('*')):
        if is_link(path):raise ValueError('Symlink/junction in storage refused')
        if path.is_file():result.append({'path':path.relative_to(root).as_posix(),'bytes':path.stat().st_size,'sha256':digest(path)})
        elif not path.is_dir():raise ValueError('Nonregular storage file refused')
    return result

class LifecyclePort(Protocol):
    def quiesce(self)->None:...
    def backup(self)->dict:...
    def stop_storage(self)->None:...
    def validate_database(self)->dict:...
    def start(self,config:StorageConfig)->None:...
    def health(self)->bool:...

class StorageCoordinator:
    def __init__(self,port:LifecyclePort,config_file,*,allowed_roots,protected_roots=()):
        self.port=port;self.path=checked_path(config_file,tuple(Path(p).resolve() for p in allowed_roots));self.allowed=allowed_roots;self.protected=protected_roots

    def current(self):return StorageConfig.validated(json.loads(self.path.read_text()),allowed_roots=self.allowed,protected_roots=self.protected)

    @contextmanager
    def exclusive(self):
        """Crash-left lease refuses subsequent writes; never steal it by wall clock."""
        lock=self.path.with_name(self.path.name+'.transition-lock')
        fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        try:
            with os.fdopen(fd,'w') as stream:
                stream.write(str(os.getpid()));stream.flush();os.fsync(stream.fileno())
            yield
        finally:lock.unlink()

    def migrate(self,new_data_root,*,expected_config_sha256):
        with self.exclusive():
            return self._migrate(new_data_root,expected_config_sha256=expected_config_sha256)

    def _migrate(self,new_data_root,*,expected_config_sha256):
        if digest(self.path)!=expected_config_sha256:raise ValueError('Configuration changed; refusing stale migration')
        old=self.current();new=StorageConfig.validated({**old.public(),'data_root':str(new_data_root),'revision':old.revision+1},
            allowed_roots=self.allowed,protected_roots=self.protected)
        if new.data_root.exists():raise ValueError('Migration target must not exist')
        if overlaps(new.data_root,old.data_root):raise ValueError('Nested/self storage migration refused')
        previous=self.path.read_bytes()
        try:
            self.port.quiesce();before=self.port.validate_database();backup=self.port.backup()
            if backup.get('result')!='PASS' or backup.get('encrypted') is not True:raise RuntimeError('Verified encrypted backup required')
            self.port.stop_storage() # Actual deployment adapter must prove every writer/DB stopped.
            source=file_manifest(old.data_root)
            parent=new.data_root.parent
            if shutil.disk_usage(parent).free<sum(r['bytes'] for r in source)+1024*1024:raise ValueError('Insufficient migration capacity')
            shutil.copytree(old.data_root,new.data_root,copy_function=shutil.copy2,symlinks=False)
            if file_manifest(new.data_root)!=source:raise RuntimeError('Storage copy integrity mismatch')
            if file_manifest(old.data_root)!=source:raise RuntimeError('Source changed while stopped')
            atomic_json(self.path,new.public())
            self.port.start(new)
            if not self.port.health() or self.port.validate_database()!=before:raise RuntimeError('Postmigration database/health mismatch')
            return {'result':'PASS','old':old.public(),'new':new.public(),'file_manifest':source,'database_before':before,
                    'database_after':before,'old_copy_preserved':True,'backup':backup}
        except BaseException:
            # Recovery is explicit; a failed recovery propagates, never reports PASS.
            self.port.stop_storage()
            atomic_json(self.path,json.loads(previous));self.port.start(old)
            if not self.port.health():raise RuntimeError('Migration failed and old service recovery failed')
            raise

    def redeploy(self,action,*,rollback=None):
        with self.exclusive():
            old=self.current();before=self.port.validate_database();raw=self.path.read_bytes()
            try:
                action(old)
                if self.path.read_bytes()!=raw:raise RuntimeError('Upgrade/rollback changed custom paths')
                if not self.port.health() or self.port.validate_database()!=before:raise RuntimeError('Release redeploy did not preserve business data')
                return {'result':'PASS','config':old.public(),'data_preserved':True}
            except BaseException:
                # Adapter restores its previous image on action failure. Never restore
                # business data as an implicit application rollback.
                atomic_json(self.path,json.loads(raw))
                if rollback is not None:rollback()
                self.port.start(old)
                if not self.port.health():raise RuntimeError('Release failed and old configuration recovery failed')
                raise
