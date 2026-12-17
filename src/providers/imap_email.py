"""Read-only IMAP provider for credit-card messages; credentials stay in SecretStore."""
import email
import imaplib
from email.header import decode_header
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from .contracts import ProviderResult
from .secrets import SecretStore


def _decode(value):
    return ''.join(part.decode(charset or 'utf-8',errors='replace') if isinstance(part,bytes) else part
                   for part,charset in decode_header(value or ''))


class _HTMLText(HTMLParser):
    def __init__(self):super().__init__();self.parts=[]
    def handle_data(self,data):
        if data.strip():self.parts.append(data.strip())


def _body_text(message):
    plain=[];html=[]
    for part in message.walk():
        if part.get_content_disposition()=='attachment':continue
        content_type=part.get_content_type()
        if content_type not in {'text/plain','text/html'}:continue
        payload=part.get_payload(decode=True) or b''
        text=payload.decode(part.get_content_charset() or 'utf-8',errors='replace')
        (plain if content_type=='text/plain' else html).append(text)
    if plain:return '\n'.join(plain)
    parser=_HTMLText()
    for value in html:parser.feed(value)
    return '\n'.join(parser.parts)


class IMAPEmailProvider:
    name='IMAP_EMAIL'
    coverage=('CREDIT_CARD_EMAIL','FINANCIAL_INBOX')
    def __init__(self,secrets=None,client_factory=imaplib.IMAP4_SSL):self.secrets=secrets or SecretStore();self.client_factory=client_factory
    def collect(self,cursor=None):
        host=self.secrets.get('EMAIL_IMAP_HOST');user=self.secrets.get('EMAIL_USERNAME');password=self.secrets.get('EMAIL_PASSWORD')
        if not all((host,user,password)):return ProviderResult('DISCONNECTED',reason='Email IMAP credentials missing')
        client=None
        try:
            client=self.client_factory(host,993);client.login(user,password);client.select('INBOX',readonly=True)
            criterion=f'UID {int(cursor)+1}:*' if cursor else 'ALL';status,data=client.uid('search',None,criterion)
            if status!='OK':raise RuntimeError('search failed')
            facts=[]
            for uid in data[0].split()[-200:]:
                try:
                    status,parts=client.uid('fetch',uid,'(BODY.PEEK[])')
                    if status!='OK':continue
                    raw=next((part[1] for part in parts if isinstance(part,tuple)),b'')
                    if not raw or len(raw)>2_000_000:continue
                    message=email.message_from_bytes(raw)
                    received=parsedate_to_datetime(message.get('Date'))
                    if not received or not received.tzinfo:continue
                    facts.append(dict(provider='CARD_EMAIL',message_id=uid.decode(),subject=_decode(message.get('Subject'))[:200],
                        text=_body_text(message)[:100000],received_at=received.isoformat(),cursor=uid.decode()))
                except Exception:
                    continue
            return ProviderResult('CONNECTED',tuple(facts))
        except Exception:return ProviderResult('DISCONNECTED',reason='Email connection or parsing failed')
        finally:
            if client:
                try:client.logout()
                except Exception:pass
