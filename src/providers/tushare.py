"""Tushare HTTP adapter. EOD/NAV facts are never labeled real-time.

Contract: https://tushare.pro/document/1?doc_id=40
NAV: https://tushare.pro/document/2?doc_id=119
Requires user's token and service permissions; no fabricated fallback on failure.
"""
import json
from datetime import datetime, timezone, date
from decimal import Decimal
from urllib.request import Request, build_opener, HTTPRedirectHandler
from .contracts import ProviderResult, MarketFact
from .secrets import SecretStore


def normalize_symbol(symbol, kind):
    value=(symbol or '').strip().upper()
    if value.isdigit() and len(value)==6:
        if kind=='NAV':return value+'.OF'
        if value[0] in {'4','8'}:return value+'.BJ'
        return value+('.SH' if value[0] in {'5','6','9'} else '.SZ')
    return value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise ValueError('Credential-bearing request cannot redirect')


class TushareProvider:
    name='TUSHARE'
    coverage=('CN_STOCK_EOD','PUBLIC_FUND_NAV')
    def __init__(self,kind='EOD',secrets=None,transport=None):
        if kind not in {'EOD','NAV'}:raise ValueError('Only EOD/NAV supported')
        self.kind=kind; self.secrets=secrets or SecretStore(); self.transport=transport or self._request

    def _request(self,body):
        request=Request('https://api.tushare.pro',data=json.dumps(body).encode(),
                        headers={'Content-Type':'application/json'},method='POST')
        with build_opener(NoRedirect()).open(request,timeout=20) as response:
            return json.loads(response.read(2_000_000),parse_float=Decimal)

    def fetch(self,symbol,day):
        day=date.fromisoformat(day).isoformat()
        symbol=normalize_symbol(symbol,self.kind)
        if not symbol or len(symbol)>32:return ProviderResult('UNKNOWN',reason='Invalid symbol')
        token=self.secrets.get('TUSHARE_TOKEN')
        if not token:return ProviderResult('DISCONNECTED',reason='TUSHARE_TOKEN missing')
        nav=self.kind=='NAV'
        fields='ts_code,nav_date,ann_date,unit_nav' if nav else 'ts_code,trade_date,close'
        body=dict(api_name='fund_nav' if nav else 'daily',token=token,
                  params={'ts_code':symbol,'nav_date' if nav else 'trade_date':day.replace('-','')},fields=fields)
        try:
            result=self.transport(body)
            if result.get('code')!=0:return ProviderResult('DISCONNECTED',reason='Provider rejected request or permissions')
            rows=[dict(zip(result['data']['fields'],r)) for r in result['data']['items']]
            facts=[]; now=datetime.now(timezone.utc).isoformat()
            for row in rows:
                if row['ts_code']!=symbol:continue
                value_day=str(row['nav_date' if nav else 'trade_date'])
                if value_day!=day.replace('-',''):continue
                price=Decimal(str(row['unit_nav' if nav else 'close']))
                # Retrieval-time publication bound: the API does not provide exact release times.
                # Historical backtests cannot treat this new download as old contemporaneous evidence.
                fact=MarketFact(symbol,price,'CNY','TUSHARE',day+'T15:00:00+08:00',now,now,'UNKNOWN',self.kind)
                facts.append(fact)
            return ProviderResult('CONNECTED' if facts else 'UNKNOWN',tuple(facts),
                'EOD/NAV; exact publication time and primary-source verification unavailable')
        except Exception:
            return ProviderResult('DISCONNECTED',reason='Provider fetch failed; inspect connection and configuration')
