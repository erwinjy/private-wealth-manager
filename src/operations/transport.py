"""Authenticated bounded IPC to the NAS service, not SSH/sudo from browser."""
import hashlib
import hmac
import secrets
import socket
import struct
import time
from .contracts import Refused
from .release_contract import canonical,parse

MAX_MESSAGE=65536


def receive(sock):
    def exact(count):
        value=b''
        while len(value)<count:
            chunk=sock.recv(count-len(value))
            if not chunk:raise Refused('OPERATIONS_TRANSPORT_TRUNCATED')
            value+=chunk
        return value
    size=struct.unpack('!I',exact(4))[0]
    if not 0<size<=MAX_MESSAGE:raise Refused('OPERATIONS_MESSAGE_BOUND')
    return parse(exact(size))


def send(sock,value):
    raw=canonical(value)
    if not 0<len(raw)<=MAX_MESSAGE:raise Refused('OPERATIONS_MESSAGE_BOUND')
    sock.sendall(struct.pack('!I',len(raw))+raw)


def signed(key,body,*,now=None):
    if len(key)<32:raise Refused('OPERATIONS_APPROVAL_KEY_REQUIRED')
    stamp=int(time.time() if now is None else now)
    payload={'body':body,'expires':stamp+30,'nonce':secrets.token_hex(32)}
    return {'payload':payload,'mac':hmac.new(key,canonical(payload),hashlib.sha256).hexdigest()}


def verify(key,envelope,*,now=None):
    if len(key)<32:raise Refused('OPERATIONS_APPROVAL_KEY_REQUIRED')
    if type(envelope) is not dict or set(envelope)!={'payload','mac'}:raise Refused('OPERATIONS_APPROVAL_SHAPE')
    p=envelope['payload'];stamp=int(time.time() if now is None else now)
    if type(p) is not dict or set(p)!={'body','expires','nonce'}:raise Refused('OPERATIONS_APPROVAL_SHAPE')
    if type(p['expires']) is not int or not stamp<p['expires']<=stamp+30:raise Refused('OPERATIONS_APPROVAL_EXPIRED')
    if type(p['nonce']) is not str or len(p['nonce'])!=64 or any(c not in 'abcdef0123456789' for c in p['nonce']):
        raise Refused('OPERATIONS_APPROVAL_NONCE')
    actual=hmac.new(key,canonical(p),hashlib.sha256).hexdigest()
    if type(envelope['mac']) is not str or not hmac.compare_digest(actual,envelope['mac']):
        raise Refused('OPERATIONS_APPROVAL_SIGNATURE')
    return p


def reply(key,request,response,*,now=None):
    """Authenticated response bound to this request, never a recycled PASS."""
    return signed(key,{'reply_to':request['payload']['nonce'],'response':response},now=now)


def verify_reply(key,request,envelope,*,now=None):
    body=verify(key,envelope,now=now)['body']
    if type(body) is not dict or set(body)!={'reply_to','response'}:
        raise Refused('OPERATIONS_RPC_RESPONSE')
    if body['reply_to']!=request['payload']['nonce']:
        raise Refused('OPERATIONS_RPC_RESPONSE_BINDING')
    value=body['response']
    if type(value) is not dict or set(value)!={'ok','data','error'} or type(value['ok']) is not bool:
        raise Refused('OPERATIONS_RPC_RESPONSE')
    if value['ok'] is not True:
        if type(value['error']) is not str or not value['error'].isupper() or len(value['error'])>96:
            raise Refused('OPERATIONS_RPC_RESPONSE')
        raise Refused(value['error'])
    if value['error'] is not None:raise Refused('OPERATIONS_RPC_RESPONSE')
    return value['data']


class UnixClient:
    def __init__(self,path,key):
        self.path,self.key=str(path),key

    def request(self,method,actor,household,body=None):
        if method not in ('status','submit','job'):raise Refused('OPERATIONS_RPC_METHOD')
        if not hasattr(socket,'AF_UNIX'):raise Refused('OPERATIONS_PROFILE_UNAVAILABLE')
        payload={'method':method,'actor':actor,'household':household,'body':body}
        request=signed(self.key,payload)
        try:
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
                s.settimeout(5);s.connect(self.path);send(s,request);value=receive(s)
        except (OSError,TimeoutError):raise Refused('OPERATIONS_AGENT_UNAVAILABLE') from None
        return verify_reply(self.key,request,value)
