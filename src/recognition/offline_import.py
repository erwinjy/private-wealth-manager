"""Bounded offline CPU extraction. User documents never leave the NAS.

An immutable, hash-pinned runtime is expanded into the existing data volume.
Native OCR/spreadsheet packages run in a separate, time-bounded process; they
are not imported into the finance API process. No installers or downloads run.
"""
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile

LOCK=threading.Lock()

class ExtractionError(ValueError):
    pass

def sha(raw):return hashlib.sha256(raw).hexdigest()

def runtime_manifest():
    folder=Path(__file__).resolve().parent/'runtime/import_cpu_v3'
    raw=(folder/'MANIFEST.json').read_bytes()
    manifest=json.loads(raw)
    if manifest.get('format')!='PWOS_OFFLINE_IMPORT_CPU_RUNTIME_V1' or manifest.get('network_required') is not False:
        raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
    return folder,manifest

def prepare_runtime(storage_root):
    folder,manifest=runtime_manifest()
    if sys.platform!='linux' or sys.version_info[:2]!=(3,13):
        raise ExtractionError('LOCAL_RECOGNITION_RUNTIME_PLATFORM_REQUIRED')
    parent=Path(storage_root)/'import-runtime'
    if parent.is_symlink():raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
    parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    root=parent/manifest['archive_sha256']
    marker=root/'PWOS_RUNTIME_READY.json'
    with LOCK:
        if root.is_symlink():raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
        if marker.is_file() and marker.read_text()==manifest['archive_sha256']:
            # The data volume is mutable. A marker alone cannot authenticate
            # executable native libraries or OCR models on the next import.
            for name,expected in manifest['members'].items():
                member=root/name
                if any(p.is_symlink() for p in (member,*member.parents)) or not member.is_file():
                    raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
                digest=hashlib.sha256()
                with member.open('rb') as stream:
                    for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
                if digest.hexdigest()!=expected:raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
            actual={p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}
            if actual!=set(manifest['members'])|{'PWOS_RUNTIME_READY.json'}:
                raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
            return root
        parts=[]
        for part in manifest['parts']:
            name=part['name']
            if Path(name).name!=name:raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
            raw=(folder/name).read_bytes()
            if len(raw)!=part['bytes'] or sha(raw)!=part['sha256']:
                raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
            parts.append(raw)
        raw=b''.join(parts)
        if len(raw)!=manifest['archive_bytes'] or sha(raw)!=manifest['archive_sha256']:
            raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
        temp=Path(tempfile.mkdtemp(prefix='preparing-',dir=parent))
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                if len(z.namelist())!=len(set(z.namelist())) or set(z.namelist())!=set(manifest['members']):
                    raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
                expanded=0
                for info in z.infolist():
                    path=PurePosixPath(info.filename)
                    if path.is_absolute() or '..' in path.parts or info.is_dir():
                        raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
                    expanded+=info.file_size
                    if info.file_size>100*1024*1024 or expanded>512*1024*1024:
                        raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
                    payload=z.read(info)
                    if sha(payload)!=manifest['members'][info.filename]:
                        raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
                    target=temp/path;target.parent.mkdir(parents=True,exist_ok=True)
                    with target.open('xb') as stream:stream.write(payload)
            (temp/'PWOS_RUNTIME_READY.json').write_text(manifest['archive_sha256'])
            # Never overwrite an existing incomplete or tampered runtime.
            if root.exists():raise ExtractionError('LOCAL_RECOGNITION_COMPONENT_INVALID')
            temp.rename(root)
        finally:
            if temp.exists():shutil.rmtree(temp)
    return root

def extract_local(path, mime, storage_root):
    root=prepare_runtime(storage_root)
    environment={k:v for k,v in os.environ.items() if k in ('PATH','SYSTEMROOT','TMPDIR','LANG','LC_ALL')}
    environment.update(OMP_NUM_THREADS='2',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='2',
                       PYTHONDONTWRITEBYTECODE='1',NO_PROXY='*')
    worker=Path(__file__).with_name('offline_import_worker.py')
    # The fixed worker accepts only validated local inbox paths, never commands,
    # URLs, credentials, arbitrary package names or caller-chosen executables.
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        try:
            result=subprocess.run([sys.executable,'-I','-B',str(worker),str(root),str(path),mime],
                stdin=subprocess.DEVNULL,stdout=output,stderr=errors,env=environment,timeout=150)
        except subprocess.TimeoutExpired as exc:
            raise ExtractionError('LOCAL_RECOGNITION_TIMED_OUT') from exc
        if output.tell()>8*1024*1024:raise ExtractionError('DOCUMENT_TOO_COMPLEX')
        output.seek(0);raw=output.read(8*1024*1024+1)
    try:payload=json.loads(raw)
    except (ValueError,UnicodeError) as exc:raise ExtractionError('LOCAL_RECOGNITION_FAILED') from exc
    if result.returncode or payload.get('ok') is not True:
        code=payload.get('error')
        allowed={'DOCUMENT_TOO_COMPLEX','DOCUMENT_PASSWORD_REQUIRED','SPREADSHEET_FORMULA_REQUIRES_VALUES',
                 'UNSUPPORTED_FILE_CONTENT','NO_READABLE_TEXT','LOCAL_RECOGNITION_FAILED'}
        raise ExtractionError(code if code in allowed else 'LOCAL_RECOGNITION_FAILED')
    return payload['data']
