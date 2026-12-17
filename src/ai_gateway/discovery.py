"""Read-only bounded loopback discovery; never downloads, starts or enables a model."""
from dataclasses import dataclass
import hashlib
import ipaddress
import re
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler
from src.ai.ollama import NoRedirect
from .adapters import strict_json

MAX_BYTES = 1024 * 1024
MAX_MODELS = 2048

@dataclass(frozen=True)
class LocalProvider:
    id: str
    kind: str
    endpoint: str

    def __post_init__(self):
        parsed = urlsplit(self.endpoint)
        if self.kind not in {'ollama','lmstudio','openai-compatible'} or not re.fullmatch(r'[a-zA-Z0-9_.-]{1,64}',self.id):
            raise ValueError('Invalid local provider identity')
        if parsed.scheme != 'http' or not ipaddress.ip_address(parsed.hostname or '').is_loopback or parsed.path not in {'','/'} or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('Discovery is restricted to numeric loopback origins')
        if not parsed.port:
            raise ValueError('Explicit local provider port required')

DEFAULTS = (LocalProvider('ollama','ollama','http://127.0.0.1:11434'),
            LocalProvider('lmstudio','lmstudio','http://127.0.0.1:1234'),
            LocalProvider('compatible-local','openai-compatible','http://127.0.0.1:8080'))

def model_key(provider, model):
    raw = provider.kind + '\0' + provider.endpoint.rstrip('/') + '\0' + model
    return 'local.' + hashlib.sha256(raw.encode()).hexdigest()[:40]

def fetch_models(provider):
    path = '/api/tags' if provider.kind == 'ollama' else '/v1/models'
    request = Request(provider.endpoint.rstrip('/')+path,headers={'Accept':'application/json'},method='GET')
    with build_opener(ProxyHandler({}),NoRedirect()).open(request,timeout=2) as response:
        raw=response.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:raise ValueError('Model directory byte limit exceeded')
    return strict_json(raw)

def discover(providers=DEFAULTS, *, transport=fetch_models):
    providers=tuple(providers)
    if len(providers)>16 or len({p.id for p in providers}) != len(providers):
        raise ValueError('Bounded distinct provider identities required')
    result=[]
    for provider in providers:
        models=[]; reason=None
        try:
            data=transport(provider)
            if not isinstance(data,dict):raise ValueError('Model directory object required')
            entries=data.get('models' if provider.kind=='ollama' else 'data')
            if not isinstance(entries,list) or len(entries)>MAX_MODELS:raise ValueError('Invalid/beyond-bound model directory')
            seen=set()
            for entry in entries:
                name=entry.get('name' if provider.kind=='ollama' else 'id') if isinstance(entry,dict) else None
                if not isinstance(name,str) or not re.fullmatch(r'[a-zA-Z0-9_./:-]{1,128}',name) or name in seen:
                    raise ValueError('Invalid or duplicate model identity')
                seen.add(name)
                models.append({'key':model_key(provider,name),'model':name,'provider_id':provider.id,
                               'endpoint':provider.endpoint,'local_protocol':'ollama' if provider.kind=='ollama' else 'openai-compatible'})
            status='ONLINE'
        except ValueError:
            status='PROTOCOL_ERROR'; reason='MALFORMED_MODEL_LIST'; models=[]
        except Exception:
            status='OFFLINE'; reason='ENDPOINT_UNREACHABLE'; models=[]
        result.append({'id':provider.id,'kind':provider.kind,'endpoint':provider.endpoint,'status':status,
                       'reason':reason,'models':models,'host_location':'GATEWAY_HOST_LOOPBACK','complete':status=='ONLINE'})
    return result
