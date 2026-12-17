"""NAS-side worker/IPC service. No subprocess or shell; effects are enrolled ops."""
import os
import re
import socket
import socketserver
import sqlite3
import stat
import struct
import threading
import time
from pathlib import Path
from .contracts import Refused
from .store import safe
from .transport import receive,send,verify,reply


def transient_sqlite_contention(error):
    """Only the operations queue's known BUSY/LOCKED failures are retryable.

    Python 3.10 on the NAS lacks sqlite_errorcode; retain its exact known error
    messages, not an allow-all OperationalError catch or a financial DB policy.
    """
    if not isinstance(error,sqlite3.OperationalError):return False
    code=getattr(error,'sqlite_errorcode',None)
    if type(code) is int:return (code&255) in (5,6)
    return str(error) in ('database is locked','database table is locked')


def worker_loop(engine,stop,failed):
    busy_since=None
    while not stop.wait(.25):
        try:ident=engine.store.live()
        except sqlite3.OperationalError as error:
            # live() is a queue read BEFORE execution. Never blindly retry a
            # possibly applied operation or discard its durable checkpoint.
            if transient_sqlite_contention(error):
                now=time.monotonic()
                if busy_since is None:busy_since=now
                if now-busy_since<15:continue
            failed.set();stop.set();return
        except Exception:
            failed.set();stop.set();return
        busy_since=None
        if ident:
            try:engine.run(ident)
            except Refused as error:
                if error.code!='OPERATIONS_BUSY':failed.set();stop.set();return
            except Exception:
                # Fail the service, then rely on its existing durable
                # rollback-first recovery. No mutation replay is added here.
                failed.set();stop.set();return


def require_worker_ready(worker,failed,stop):
    if failed.is_set() or not worker.is_alive():
        failed.set();stop.set()
        raise Refused('OPERATIONS_WORKER_UNAVAILABLE')


def dispatch(engine,key,envelope,*,now=None):
    p=verify(key,envelope,now=now);body=p['body']
    if type(body) is not dict or set(body)!={'method','actor','household','body'}:
        raise Refused('OPERATIONS_RPC_SHAPE')
    if type(body['actor']) is not str or type(body['household']) is not str:
        raise Refused('OPERATIONS_RPC_IDENTITY')
    actor,household=body['actor'],body['household']
    engine.authorize(actor,household)
    method=body['method']
    if method not in ('status','submit','job'):raise Refused('OPERATIONS_RPC_METHOD')
    engine.store.nonce(p['nonce'],p['expires'],int(time.time() if now is None else now))
    if method=='status':
        if body['body'] is not None:raise Refused('OPERATIONS_RPC_SHAPE')
        return engine.status(actor,household)
    if method=='submit':return engine.submit(actor,household,body['body'])
    request=body['body']
    if type(request) is not dict or set(request)!={'job_id'} or type(request['job_id']) is not str or not re.fullmatch('[a-f0-9]{32}',request['job_id']):
        raise Refused('OPERATIONS_RPC_JOB_ID')
    return engine.public_job(actor,household,request['job_id'])


def validate_listener(listener,path):
    """Service manager owns socket lifecycle; never sweep a stale socket."""
    path=safe(path)
    info=path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid not in (0,os.geteuid()) or info.st_mode&0o007:
        raise Refused('ENROLLED_SOCKET_IDENTITY_REQUIRED')
    if listener.family!=socket.AF_UNIX or listener.getsockname()!=str(path) or not listener.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN):
        raise Refused('ENROLLED_LISTENER_IDENTITY_REQUIRED')


def serve(engine,key,path,*,peer_uid,stop=None,listener=None):
    if os.name!='posix' or not hasattr(socket,'SO_PEERCRED'):
        raise Refused('NAS_LINUX_IPC_PROFILE_REQUIRED')
    path=safe(path);parent=path.parent
    if not parent.is_dir():raise Refused('ENROLLED_IPC_PARENT_REQUIRED')
    info=parent.stat()
    if info.st_uid not in (0,os.geteuid()) or info.st_mode&0o022:
        raise Refused('PROTECTED_IPC_PARENT_REQUIRED')
    if listener is not None:
        validate_listener(listener,path)
    elif path.exists() or path.is_symlink():
        # Never unlink a socket merely because another process looks offline.
        raise Refused('EXISTING_AGENT_SOCKET_REQUIRES_IDENTITY_RECOVERY')
    stop=stop or threading.Event()
    failed=threading.Event()

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.settimeout(5)
            request=None
            try:
                _,uid,_=struct.unpack('3i',self.request.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                if uid!=peer_uid:raise Refused('OPERATIONS_IPC_PEER_DENIED')
                request=receive(self.request)
                require_worker_ready(worker,failed,stop)
                value=dispatch(engine,key,request)
                require_worker_ready(worker,failed,stop)
                send(self.request,reply(key,request,{'ok':True,'data':value,'error':None}))
            except Exception as e:
                # Only authenticated requests receive an authenticated result.
                # An untrusted shape must never be used to construct a reply.
                try:
                    verify(key,request)
                    send(self.request,reply(key,request,{'ok':False,'data':None,'error':e.code if isinstance(e,Refused) else 'UNCLASSIFIED_FAIL_CLOSED'}))
                except Exception:pass

    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads=True

    server=Server(str(path),Handler,bind_and_activate=listener is None)
    if listener is not None:
        server.socket.close();server.socket=listener.dup()
    with server:
        if listener is None:os.chmod(path,0o600)
        engine.recover() # persisted mutation => rollback-first on restart.
        worker=threading.Thread(target=worker_loop,args=(engine,stop,failed),daemon=True);worker.start()
        server.timeout=.5
        while not stop.is_set():server.handle_request()
        worker.join(timeout=2)
        if failed.is_set():raise Refused('OPERATIONS_WORKER_UNAVAILABLE')
    # Socket activation permits safe restart without unlinking another service.
    # Direct mode deliberately remains fail-closed on an existing socket.
