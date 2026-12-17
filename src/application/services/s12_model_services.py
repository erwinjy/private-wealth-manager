"""Discovery and explicit configuration through the existing S12 registry file."""
from dataclasses import asdict
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import threading
from src.ai_gateway.contracts import ModelConfig, ModelRegistry
from src.ai_gateway.discovery import DEFAULTS, LocalProvider, discover
from src.ai_gateway.privacy import digest, dumps
from src.api.errors import conflict, validation
from src.models.entities import AuditLog

class S12ModelService:
    def __init__(self, application_service, *, config_path=None, admin_ids=(), discovery=discover):
        self.service=application_service
        self.path=Path(config_path).absolute() if config_path else None
        self.admin_ids=frozenset(admin_ids)
        self.discovery=discovery
        self.lock=threading.RLock()
        self._owns_file_lock=False

    def can_configure(self, actor):
        return self.path is not None and actor in self.admin_ids

    def synchronize(self):
        with self.lock:
            if self.path:
                if self.path.with_name(self.path.name+'.lock').exists() and not self._owns_file_lock:
                    raise conflict('Unfinished registry write; explicit recovery required')
                if any(p.is_symlink() for p in (self.path, *self.path.parents)):
                    raise validation('Registry symlink paths are not permitted')
                from src.api.s12_run import load_registry
                self.service.gateway.registry=load_registry(self.path)

    def catalog(self, actor):
        with self.lock:
            self.synchronize()
            registry=self.service.gateway.registry
            providers=list(DEFAULTS)
            known={(p.endpoint,p.kind) for p in providers}
            for config in registry.entries():
                if config.provider=='local':
                    kind='ollama' if config.local_protocol=='ollama' else 'openai-compatible'
                    if (config.endpoint,kind) not in known:
                        providers.append(LocalProvider('configured-'+digest(config.endpoint)[:20],kind,config.endpoint));known.add((config.endpoint,kind))
            observed=self.discovery(providers)
            for provider in observed:
                for model in provider['models']:
                    matching=next((config for config in registry.entries() if config.provider=='local' and config.endpoint==model['endpoint'] and config.model==model['model'] and config.local_protocol==model['local_protocol']),None)
                    if matching: model['key']=matching.key
                    model['enabled']=bool(matching and matching.enabled)
            configs=[{'key':c.key,'model':c.model,'provider':c.provider,'enabled':c.enabled,
                      'endpoint':c.endpoint,'local_protocol':c.local_protocol,'cloud':c.cloud,
                      'connection': {
                          'cloud_allowed': c.cloud_allowed, 'has_credential': bool(c.secret_name),
                          'output_limit': c.output_limit, 'context_bytes': c.context_bytes,
                          'timeout_seconds': c.timeout_seconds,
                          'rate_card': ({'version':c.rate_card.version, 'effective_at':c.rate_card.effective_at,
                              'currency':c.rate_card.currency,
                              'input_per_million':format(c.rate_card.input_per_million,'f'),
                              'output_per_million':format(c.rate_card.output_per_million,'f')}
                              if c.rate_card else None),
                      } if self.can_configure(actor) else None} for c in registry.entries()]
            all_live={model['key'] for p in observed for model in p['models']}
            default=registry.default_key
            invalid=bool(default and (not registry.get(default).enabled or (registry.get(default).provider=='local' and default not in all_live)))
            revision=digest(self.path.read_bytes().hex()) if self.path else digest(configs)
            return {'providers':observed,'configured_models':configs,'default_key':default,'default_invalid':invalid,
                    'task_routes':registry.task_routes,'can_configure':self.can_configure(actor),
                    'configuration_revision':revision,'discovery_location':'GATEWAY_HOST_LOOPBACK',
                    'financial_writes':0}

    def save_connection(self, body, *, actor, expected_revision):
        """Append a config version; credentials never enter registry/history/audit."""
        if not self.can_configure(actor):
            raise validation('Explicit model-configuration administrator and registry file required')
        import secrets
        from src.ai_gateway.connection_setup import connection_config
        from src.providers.secrets import SecretStore
        value = dict(body)
        credential = value.pop('api_key', None)
        if credential is not None and (not isinstance(credential, str) or
                not 1 <= len(credential) <= 4096 or any(ord(c) < 33 or ord(c) > 126 for c in credential)):
            raise validation('Bounded non-whitespace credential required')
        self.synchronize()
        preliminary = connection_config(value)
        prior = next((c for c in self.service.gateway.registry.entries() if c.key == preliminary.key), None)
        if prior:
            # Editing price or timeout must not silently discard existing limits
            # or the administrator's read-tool capability configuration.
            for name in ('output_limit', 'context_bytes', 'timeout_seconds', 'capabilities'):
                value.setdefault(name, getattr(prior, name))
        reference = ('AI_' + secrets.token_hex(24).upper()) if credential else (prior.secret_name if prior else None)
        config = connection_config(value, secret_name=reference)
        if config.cloud and config.enabled and not reference:
            raise validation('Cloud credential required before enabling')
        if not config.cloud and credential:
            raise validation('Local relay does not accept cloud credentials')
        return self.configure({'action':'REGISTER_CONNECTION','key':config.key,'config':config,
                               'credential':credential}, actor=actor, expected_revision=expected_revision)

    def check_connection(self, body, *, actor):
        if not self.can_configure(actor):
            raise validation('Model configuration administrator required')
        from src.ai_gateway.connection_setup import connection_config, probe_connection
        from src.providers.secrets import SecretStore
        value = dict(body)
        credential = value.pop('api_key', None)
        if credential is not None and (not isinstance(credential, str) or
                not 1 <= len(credential) <= 4096 or any(ord(c) < 33 or ord(c) > 126 for c in credential)):
            raise validation('Bounded non-whitespace credential required')
        config = connection_config({**value, 'enabled':False})
        if credential is None and config.cloud:
            self.synchronize()
            prior = next((c for c in self.service.gateway.registry.entries() if c.key == config.key), None)
            if prior and prior.secret_name:
                credential = (self.service.gateway.secrets or SecretStore()).get(prior.secret_name)
        return probe_connection(value, credential=credential)

    def configure(self, command, *, actor, expected_revision):
        if not self.can_configure(actor):
            raise validation('Explicit model-configuration administrator and registry file required')
        with self.lock:
            lockpath=self.path.with_name(self.path.name+'.lock')
            try:fd=os.open(lockpath,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            except FileExistsError:raise conflict('Model configuration busy; no stale-lock deletion') from None
            original=None; changed=False; committed=False; temporary=None; pending_created=False
            try:
                os.close(fd)
                self._owns_file_lock=True
                if self.path.is_symlink() or not self.path.is_file():raise validation('Existing real registry file required')
                catalog=self.catalog(actor)
                if catalog['configuration_revision'] != expected_revision:raise conflict('Model registry revision changed')
                original=self.path.read_bytes()
                registry=self.service.gateway.registry
                values={c.key:c for c in registry.entries()}
                key=command['key'];action=command['action']
                if action=='REGISTER_CONNECTION':
                    config=command['config']
                    if not isinstance(config,ModelConfig) or config.key!=key:raise validation('Exact connection identity required')
                    values[key]=config
                elif action=='ENABLE':
                    if key in values:
                        from dataclasses import replace
                        current = values[key]
                        if current.cloud and not (current.cloud_allowed and current.rate_card and current.secret_name):
                            raise validation('请先编辑此连接，补齐价格、云端调用许可和密钥，再启用模型。')
                        values[key]=replace(values[key],enabled=True)
                    else:
                        found=next((m for p in catalog['providers'] for m in p['models'] if m['key']==key),None)
                        if found is None:raise validation('Only a currently discovered model can be registered')
                        values[key]=ModelConfig(key=key,provider='local',model=found['model'],endpoint=found['endpoint'],
                                                local_protocol=found['local_protocol'],enabled=True)
                elif action=='DISABLE':
                    from dataclasses import replace
                    if key not in values:raise validation('Unknown model')
                    values[key]=replace(values[key],enabled=False)
                elif action not in {'SET_DEFAULT','TASK_ROUTE'}:raise validation('Unknown configuration action')
                default=key if action=='SET_DEFAULT' else registry.default_key
                routes=dict(registry.task_routes)
                if action=='TASK_ROUTE':routes[command['task']]=command['keys']
                if action in {'SET_DEFAULT','TASK_ROUTE'}:
                    keys=[default] if action=='SET_DEFAULT' else command['keys']
                    if any(k not in values or not values[k].enabled for k in keys):raise validation('Routing requires enabled configured models')
                checked=ModelRegistry(values.values(),default_key=default,task_routes=routes)
                def public_encode(value):
                    if isinstance(value,Decimal):return format(value,'f')
                    raise TypeError('Unsupported model config value')
                blob=json.dumps({'models':[asdict(c) for c in checked.entries()],
                                 'routing':{'default_key':checked.default_key,'tasks':checked.task_routes}},default=public_encode).encode()
                if len(blob)>64000:raise validation('Model registry exceeds existing bound')
                if action=='REGISTER_CONNECTION' and command.get('credential') is not None:
                    from src.providers.secrets import SecretStore
                    try:
                        (self.service.gateway.secrets or SecretStore()).set(config.secret_name,command['credential'])
                    except Exception:
                        raise validation('Private credential storage unavailable; configuration unchanged') from None
                # Preserve an immutable old version before switching the single authority.
                history=self.path.with_name(self.path.name+'.history-'+hashlib.sha256(original).hexdigest())
                if history.exists():
                    if history.is_symlink() or history.read_bytes()!=original:raise conflict('Registry history identity mismatch')
                else:
                    with history.open('xb') as stream:stream.write(original)
                    os.chmod(history,0o600)
                temporary=self.path.with_name(self.path.name+'.pending')
                with temporary.open('xb') as stream:
                    pending_created=True
                    stream.write(blob);stream.flush();os.fsync(stream.fileno())
                os.chmod(temporary,0o600)
                with self.service.db.atomic() as session:
                    session.add(AuditLog(action='S12_MODEL_CONFIGURATION',payload=dumps({'actor_hash':digest(actor),
                        'action':action,'key':key,'old_sha256':digest(original.hex()),'new_sha256':digest(blob.hex()),'financial_writes':0})))
                    os.replace(temporary,self.path);changed=True
                committed=True
                self.service.gateway.registry=checked
                return self.catalog(actor)
            except Exception:
                if changed and not committed and original is not None:
                    rollback=self.path.with_name(self.path.name+'.rollback')
                    with rollback.open('xb') as stream:stream.write(original);stream.flush();os.fsync(stream.fileno())
                    os.chmod(rollback,0o600);os.replace(rollback,self.path)
                raise
            finally:
                if pending_created and temporary and temporary.exists():temporary.unlink()
                self._owns_file_lock=False
                lockpath.unlink()
