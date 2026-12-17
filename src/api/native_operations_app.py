"""Candidate wrapper; historical app factories/core modules remain unchanged."""
from src.api.native_operations import attach_native_operations
import os
from pathlib import Path
import stat
from src.operations.transport import UnixClient
from src.operations.release_contract import parse
from src.application.services.client_metadata import ClientMetadataService

CANDIDATE='PrivateWealthManager-1.0-RC34.12-native-operations-candidate'
VERSION='1.0.0-rc34.12-native-operations-candidate'


def attach_release_identity(app):
    if app.state.candidate!='PrivateWealthManager-1.0-RC34.11-readmodel-candidate':
        raise RuntimeError('EXACT_C88_PARENT_APP_REQUIRED')
    ai_release=os.getenv('PWOS_AI_CONNECTIONS_RELEASE')
    if ai_release not in (None,'RC34.13'):
        raise RuntimeError('Exact AI connections release profile required')
    version='1.0.0-rc34.13-ai-connections' if ai_release else VERSION
    candidate='PrivateWealthManager-1.0-RC34.13-ai-connections' if ai_release else CANDIDATE
    manifest={**app.state.client_application_manifest,'candidate':candidate,
              'application_version':version,'input_baseline':'C88-RC34.11+existing-native-operations-UI'}
    app.state.client_application_manifest=manifest
    app.state.client_metadata=ClientMetadataService(app.state.service.db,manifest)
    app.version=version
    app.state.candidate=candidate
    app.openapi_schema=None
    return app


def enrollment_file(value,*,private=False):
    path=Path(value)
    info=path.lstat()
    if not path.is_absolute() or path.resolve()!=path or not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>16384:
        raise RuntimeError('protected operations enrollment required')
    if os.name=='posix':
        permitted=(0,os.geteuid()) if private else (0,)
        if info.st_uid not in permitted or info.st_mode&(0o077 if private else 0o022):
            raise RuntimeError('protected operations enrollment owner required')
        for parent in path.parents:
            p=parent.lstat()
            if not stat.S_ISDIR(p.st_mode) or p.st_uid!=0 or p.st_mode&0o022:
                raise RuntimeError('protected operations enrollment ancestor required')
    return path


def read_enrollment(value,*,private=False):
    """Read the checked object through one descriptor; refuse path replacement."""
    path=enrollment_file(value,private=private)
    before=path.lstat()
    def identity(info):
        # Windows directory-entry ctime can lag fstat after file creation.
        # Keep POSIX change-time checks, and identity/size/mtime on both profiles.
        return (info.st_dev,info.st_ino,info.st_mode,info.st_uid,info.st_gid,
                info.st_nlink,info.st_size,info.st_mtime_ns,
                info.st_ctime_ns if os.name!='nt' else None)
    fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_BINARY',0))
    try:
        opened=os.fstat(fd)
        if identity(opened)!=identity(before) or not stat.S_ISREG(opened.st_mode) or opened.st_nlink!=1:
            raise RuntimeError('operations enrollment identity changed')
        raw=b''
        while len(raw)<=16384:
            chunk=os.read(fd,min(4096,16385-len(raw)))
            if not chunk:break
            raw+=chunk
        if len(raw)!=before.st_size or identity(os.fstat(fd))!=identity(before) or identity(path.lstat())!=identity(before):
            raise RuntimeError('operations enrollment changed while reading')
        return raw
    finally:os.close(fd)


def build_app():
    from src.api.readmodel_app import build_app as parent
    options={}
    configured=os.getenv('PWOS_OPERATIONS_CONFIG')
    if configured:
        value=parse(read_enrollment(configured))
        if set(value)!={'format','socket_path','approval_key_file','admin_grants'} or value['format']!='PWOS_NATIVE_OPERATIONS_ENROLLMENT_V1':
            raise RuntimeError('operations enrollment format invalid')
        grants=value['admin_grants']
        if not isinstance(grants,list) or not grants or any(not isinstance(row,list) or len(row)!=2 or not all(isinstance(x,str) and x for x in row) for row in grants):
            raise RuntimeError('explicit operations administrator required')
        key=read_enrollment(value['approval_key_file'],private=True)
        if len(key)<32:raise RuntimeError('operations approval key invalid')
        socketpath=Path(value['socket_path'])
        if not socketpath.is_absolute() or socketpath.resolve()!=socketpath:
            raise RuntimeError('canonical operations socket required')
        options={'client':UnixClient(value['socket_path'],key),'admin_grants':grants}
    app=attach_native_operations(parent(),**options)
    # The service is NOT auto-enrolled. An authenticated admin cannot turn a
    # missing privileged agent into an online/successful agent through a flag.
    from src.api.local_ai_runtime import attach_local_ai_transport
    return attach_local_ai_transport(attach_release_identity(app))
