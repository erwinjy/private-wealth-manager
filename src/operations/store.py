"""Separate bounded operational job store. NOT financial Schema14 or truth."""
from contextlib import contextmanager
from pathlib import Path
import os
from . import sqlite_runtime as sqlite3
import stat
import threading
import uuid
import weakref
from .contracts import Refused, TERMINAL
from .release_contract import canonical,parse


def safe(path):
    path=Path(path).absolute()
    if path.resolve()!=path:raise Refused('OPERATIONAL_STATE_SYMLINK_REFUSED')
    for p in (path,*path.parents):
        if p.is_symlink():raise Refused('OPERATIONAL_STATE_SYMLINK_REFUSED')
    return path


class Store:
    """Single instance lease + SQLite atomic checkpoints; core DB never opened."""
    def __init__(self,root):
        self._transaction_gate=threading.RLock()
        self.root=safe(root)
        if not self.root.exists():self.root.mkdir(mode=0o700,parents=False)
        info=self.root.stat()
        if os.name=='posix' and (info.st_uid!=os.geteuid() or info.st_mode&0o077):
            raise Refused('PRIVATE_OPERATIONAL_ROOT_REQUIRED')
        self.path=safe(self.root/'operations.sqlite3')
        if self.path.exists():
            info=self.path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                raise Refused('SINGLE_LINK_OPERATIONAL_STATE_REQUIRED')
            if os.name=='posix' and (info.st_uid!=os.geteuid() or info.st_mode&0o077):
                raise Refused('PRIVATE_OPERATIONAL_STATE_REQUIRED')
        else:
            fd=os.open(self.path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600);os.close(fd)
        self._validate_sidecars()
        # One idle anchor prevents checkpoint/cleanup on every short connection.
        # It is not a second store or a second schema. All commits remain FULL.
        self._anchor=sqlite3.connect(self.path,timeout=2,isolation_level=None,check_same_thread=False)
        self._close_anchor=weakref.finalize(self,self._anchor.close)
        self._closed=False
        try:
            mode=self._anchor.execute('PRAGMA journal_mode=WAL').fetchone()[0]
            if mode!='wal':raise Refused('OPERATIONS_WAL_UNAVAILABLE')
            self._anchor.execute('PRAGMA synchronous=FULL')
            self._anchor.execute('PRAGMA foreign_keys=ON')
            if self._anchor.execute('PRAGMA synchronous').fetchone()[0]!=2:
                raise Refused('OPERATIONS_FULL_SYNC_REQUIRED')
        except BaseException:
            self._closed=True;self._close_anchor();raise
        with self.transaction() as c:
            c.executescript('''
            CREATE TABLE IF NOT EXISTS operational_jobs(
              id TEXT PRIMARY KEY, actor TEXT NOT NULL, household TEXT NOT NULL,
              idem TEXT NOT NULL, fingerprint TEXT NOT NULL, intent BLOB NOT NULL,
              status TEXT NOT NULL, phase INTEGER NOT NULL DEFAULT 0,
              mutating INTEGER NOT NULL DEFAULT 0, error TEXT,
              UNIQUE(actor,idem));
            CREATE TABLE IF NOT EXISTS operational_events(
              job TEXT NOT NULL REFERENCES operational_jobs(id), seq INTEGER NOT NULL,
              phase TEXT NOT NULL, result TEXT NOT NULL, proof BLOB,
              PRIMARY KEY(job,seq));
            CREATE TABLE IF NOT EXISTS operational_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS operational_nonces(nonce TEXT PRIMARY KEY,expires INTEGER NOT NULL);
            CREATE UNIQUE INDEX IF NOT EXISTS operational_single_live_job
              ON operational_jobs((1)) WHERE status IN ('QUEUED','RUNNING','RECOVERY_REQUIRED');
            ''')
        # Open the anchor's actual WAL read handle. PRAGMAs alone do not do so;
        # otherwise closing a request connection still checkpoints each time.
        self._anchor.execute('SELECT key FROM operational_settings LIMIT 1').fetchone()

    @contextmanager
    def execution_lease(self):
        p=safe(self.root/'EXECUTION.lock')
        fd=os.open(p,os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
        try:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                raise Refused('OPERATIONAL_LEASE_IDENTITY')
            if os.name=='posix':
                import fcntl
                try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise Refused('OPERATIONS_BUSY') from None
            else:
                import msvcrt
                if info.st_size==0:os.write(fd,b'1');os.fsync(fd)
                os.lseek(fd,0,os.SEEK_SET)
                try:msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
                except OSError:raise Refused('OPERATIONS_BUSY') from None
            yield
        finally:os.close(fd)

    def _validate_sidecars(self):
        for suffix in ('-wal','-shm','-journal'):
            path=safe(Path(str(self.path)+suffix))
            if path.exists():
                info=path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                    raise Refused('OPERATIONAL_SIDECAR_IDENTITY')
                if os.name=='posix' and (info.st_uid!=os.geteuid() or info.st_mode&0o077):
                    raise Refused('PRIVATE_OPERATIONAL_SIDECAR_REQUIRED')

    @contextmanager
    def transaction(self,*,readonly=False):
        # BEGIN IMMEDIATE belongs to this local operational SQLite file ONLY;
        # it is never sent to PostgreSQL or the frozen financial DB.
        if not self._transaction_gate.acquire(timeout=2):
            raise sqlite3.OperationalError('database is locked')
        try:
            if self._closed:raise Refused('OPERATIONS_STORE_CLOSED')
            safe(self.path)
            self._validate_sidecars()
            c=(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,timeout=2,isolation_level=None)
                if readonly else sqlite3.connect(self.path,timeout=2,isolation_level=None))
            c.row_factory=sqlite3.Row
            c.execute('PRAGMA foreign_keys=ON');c.execute('PRAGMA synchronous=FULL')
            try:
                # Queries use a consistent read-only snapshot, not a writer reservation.
                c.execute('BEGIN' if readonly else 'BEGIN IMMEDIATE');yield c;c.commit()
            except BaseException:
                c.rollback();raise
            finally:c.close()
        finally:self._transaction_gate.release()

    def close(self):
        if not self._transaction_gate.acquire(timeout=2):
            raise sqlite3.OperationalError('database is locked')
        try:
            if not self._closed:self._closed=True;self._close_anchor()
        finally:self._transaction_gate.release()

    def admit(self,actor,household,intent,fingerprint):
        with self.transaction() as c:
            row=c.execute('SELECT * FROM operational_jobs WHERE actor=? AND idem=?',
                (actor,intent['idempotency_key'])).fetchone()
            if row:
                if row['fingerprint']!=fingerprint or row['household']!=household:
                    raise Refused('IDEMPOTENCY_CONFLICT')
                return row['id'],True
            if c.execute("SELECT 1 FROM operational_jobs WHERE status IN ('QUEUED','RUNNING','RECOVERY_REQUIRED') LIMIT 1").fetchone():
                raise Refused('OPERATIONS_BUSY')
            ident=uuid.uuid4().hex
            c.execute('INSERT INTO operational_jobs(id,actor,household,idem,fingerprint,intent,status) VALUES(?,?,?,?,?,?,?)',
                (ident,actor,household,intent['idempotency_key'],fingerprint,canonical(intent),'QUEUED'))
            return ident,False

    def read(self,ident):
        with self.transaction(readonly=True) as c:
            r=c.execute('SELECT * FROM operational_jobs WHERE id=?',(ident,)).fetchone()
            if not r:raise Refused('OPERATION_NOT_FOUND')
            value=dict(r);value['intent']=parse(value['intent'])
            value['events']=[{**dict(e),'proof':parse(e['proof']) if e['proof'] else None}
                for e in c.execute('SELECT seq,phase,result,proof FROM operational_events WHERE job=? ORDER BY seq LIMIT 64',(ident,))]
            return value

    def live(self):
        # Preserve the worker's conservative writable-queue readiness probe.
        with self.transaction() as c:
            row=c.execute("SELECT id FROM operational_jobs WHERE status IN ('QUEUED','RUNNING','RECOVERY_REQUIRED') ORDER BY rowid LIMIT 1").fetchone()
            return row['id'] if row else None

    def event(self,ident,step,result,proof=None,**updates):
        allowed={'status','phase','mutating','error'}
        if set(updates)-allowed:raise Refused('UNKNOWN_CHECKPOINT_FIELD')
        with self.transaction() as c:
            seq=c.execute('SELECT COALESCE(MAX(seq),0)+1 FROM operational_events WHERE job=?',(ident,)).fetchone()[0]
            if seq>64:raise Refused('OPERATION_EVENT_BOUND')
            c.execute('INSERT INTO operational_events VALUES(?,?,?,?,?)',
                (ident,seq,step,result,canonical(proof) if proof else None))
            for key,value in updates.items():
                c.execute(f'UPDATE operational_jobs SET {key}=? WHERE id=?',(value,ident))

    def history(self,limit=20,*,actor=None,household=None):
        if type(limit) is not int or not 1<=limit<=20:raise Refused('HISTORY_LIMIT')
        with self.transaction(readonly=True) as c:
            if actor is not None and household is not None:
                return [dict(r) for r in c.execute('SELECT id,status,phase,error FROM operational_jobs WHERE actor=? AND household=? ORDER BY rowid DESC LIMIT ?',(actor,household,limit))]
            return [dict(r) for r in c.execute('SELECT id,status,phase,error FROM operational_jobs ORDER BY rowid DESC LIMIT ?',(limit,))]

    def nonce(self,nonce,expires,now):
        with self.transaction() as c:
            c.execute('DELETE FROM operational_nonces WHERE expires<?',(now,))
            if c.execute('SELECT COUNT(*) FROM operational_nonces').fetchone()[0]>=10000:
                raise Refused('APPROVAL_NONCE_CAPACITY')
            try:c.execute('INSERT INTO operational_nonces VALUES(?,?)',(nonce,expires))
            except sqlite3.IntegrityError:raise Refused('APPROVAL_REPLAY') from None
