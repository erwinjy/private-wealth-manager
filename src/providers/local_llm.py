"""Local-only LLM provider. The caller must validate proposals deterministically."""
import json
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,ProxyHandler
from .contracts import ProviderResult
from .secrets import public_context


class LocalLLMProvider:
    def __init__(self,url='http://127.0.0.1:11434',model='',transport=None):
        parsed=urlsplit(url)
        if parsed.scheme!='http' or parsed.hostname not in {'127.0.0.1','localhost','::1'} or parsed.username or parsed.password:
            raise ValueError('LLM endpoint must be local HTTP')
        self.url=url.rstrip('/');self.model=model;self.transport=transport or self._request
    def _request(self,body):
        request=Request(self.url+'/api/generate',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'},method='POST')
        with build_opener(ProxyHandler({})).open(request,timeout=45) as response:return json.loads(response.read(1_000_000))
    def propose(self,evidence):
        if not self.model:return ProviderResult('DISCONNECTED',reason='Local model not configured')
        safe=public_context(evidence)
        try:
            result=self.transport({'model':self.model,'stream':False,'format':'json','prompt':json.dumps(safe,ensure_ascii=False)})
            value=json.loads(result.get('response','{}'))
            return ProviderResult('CONNECTED',(public_context(value),))
        except Exception:return ProviderResult('DISCONNECTED',reason='Local LLM unavailable or invalid JSON')
