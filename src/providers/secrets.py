"""No secrets in SQLite settings, logs or model contexts."""
import os
import re


class SecretStore:
    def get(self,name):
        if not re.fullmatch('[A-Z][A-Z0-9_]{1,63}',name):
            raise ValueError('Invalid secret name')
        try:
            import keyring
            value=keyring.get_password('private-wealth-manager',name)
            if value:return value
        except Exception:
            pass
        return os.environ.get('PWM_'+name)

    def set(self,name,value):
        if not re.fullmatch('[A-Z][A-Z0-9_]{1,63}',name):
            raise ValueError('Invalid secret name')
        try:
            import keyring
            keyring.set_password('private-wealth-manager',name,value)
        except Exception:
            raise RuntimeError('OS Keyring unavailable; use a private environment variable') from None


def public_context(value):
    """Strict recursive field filter before evidence export; reject secret-like keys."""
    forbidden=('password','secret','token','api_key','authorization','cvv','otp','card_number')
    if isinstance(value,dict):
        if any(any(word in str(k).lower() for word in forbidden) for k in value):
            raise ValueError('Secret field forbidden in evidence')
        return {str(k):public_context(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [public_context(v) for v in value]
    if isinstance(value,(str,int,bool)) or value is None:return value
    from decimal import Decimal
    if isinstance(value,Decimal):return str(value)
    raise ValueError('Unsupported evidence type')
