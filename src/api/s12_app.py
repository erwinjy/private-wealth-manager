"""Opt-in authenticated S12 API: typed analysis, no financial mutation tool route."""
from datetime import datetime
import os
from typing import Literal
from fastapi import APIRouter, Request, Header
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from src.api.s11_app import create_s11_app
from src.api.app import ERROR_RESPONSES
from src.application.services.s12_services import S12ApplicationService
from src.ai_gateway.contracts import aware, exact
from src.application.services.s12_model_services import S12ModelService

Task = Literal['chat', 'analysis', 'coding', 'summarize', 'research', 'structured_output']

class DiscoveredModel(BaseModel):
    key: str
    model: str
    provider_id: str
    endpoint: str
    local_protocol: Literal['ollama', 'openai-compatible']
    enabled: bool

class LocalProviderResponse(BaseModel):
    id: str
    kind: Literal['ollama', 'lmstudio', 'openai-compatible']
    endpoint: str
    status: Literal['ONLINE', 'OFFLINE', 'PROTOCOL_ERROR']
    reason: str | None
    models: list[DiscoveredModel]
    host_location: Literal['GATEWAY_HOST_LOOPBACK']
    complete: bool

class ConnectionSettings(BaseModel):
    cloud_allowed: bool
    has_credential: bool
    output_limit: int
    context_bytes: int
    timeout_seconds: int
    rate_card: dict[str, str] | None


class ConfiguredModel(BaseModel):
    key: str
    model: str
    provider: Literal['local', 'openai', 'compatible']
    enabled: bool
    endpoint: str
    local_protocol: Literal['ollama', 'openai-compatible']
    cloud: bool
    connection: ConnectionSettings | None = None

class ModelCatalog(BaseModel):
    providers: list[LocalProviderResponse]
    configured_models: list[ConfiguredModel]
    default_key: str | None
    default_invalid: bool
    task_routes: dict[Task, list[str]]
    can_configure: bool
    configuration_revision: str
    discovery_location: Literal['GATEWAY_HOST_LOOPBACK']
    financial_writes: Literal[0]

class ModelCatalogEnvelope(BaseModel):
    data: ModelCatalog

class ModelCommand(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['ENABLE', 'DISABLE', 'SET_DEFAULT', 'TASK_ROUTE']
    key: str = Field(min_length=1, max_length=64)
    task: Task | None = None
    keys: list[str] = Field(default_factory=list, max_length=3)
    expected_revision: str = Field(pattern='^[a-f0-9]{64}$')


class ModelRateInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: str = Field(min_length=1, max_length=64)
    effective_at: datetime
    currency: str = Field(pattern='^[A-Z]{3}$')
    input_per_million: str = Field(pattern=r'^\d+(\.\d+)?$')
    output_per_million: str = Field(pattern=r'^\d+(\.\d+)?$')

    @field_validator('effective_at')
    @classmethod
    def aware_rate(cls, value):
        aware(value)
        return value


class ModelConnectionInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    provider: Literal['local', 'openai', 'compatible']
    endpoint: str = Field(min_length=1, max_length=512)
    model: str = Field(min_length=1, max_length=128)
    local_protocol: Literal['ollama', 'openai-compatible'] = 'ollama'
    api_key: SecretStr | None = Field(default=None, max_length=4096)
    enabled: bool = False
    cloud_allowed: bool = False
    rate_card: ModelRateInput | None = None
    output_limit: int | None = Field(default=None, strict=True, ge=32, le=4096)
    context_bytes: int | None = Field(default=None, strict=True, ge=256, le=64000)
    timeout_seconds: int | None = Field(default=None, strict=True, ge=1, le=60)


class SaveModelConnection(ModelConnectionInput):
    expected_revision: str = Field(pattern='^[a-f0-9]{64}$')


class ModelConnectionCheck(BaseModel):
    status: Literal['ONLINE', 'OFFLINE', 'PROTOCOL_ERROR', 'NOT_CONFIGURED', 'UNAVAILABLE']
    reason: str | None
    models: list[str]
    selected_model_available: bool
    inference_verified: Literal[False]
    financial_writes: Literal[0]


class ModelConnectionCheckEnvelope(BaseModel):
    data: ModelConnectionCheck


class InferenceCheckInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    cloud_consent: bool = False
    budget: str = Field(default='0', pattern=r'^\d+(\.\d+)?$')
    budget_currency: str = Field(default='USD', pattern='^[A-Z]{3}$')


class AnalysisRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    scope: str = 'personal'
    model_keys: list[str] | None = Field(default=None, min_length=1, max_length=3)
    task: Task | None = None
    selected_model_key: str | None = Field(default=None, min_length=1, max_length=64)
    allow_fallback: bool = False
    question: str = Field(default='', max_length=12000)
    economic_as_of: datetime
    knowledge_as_of: datetime | None = None
    requested_at: datetime
    currency: str = Field(default='CNY', pattern='^[A-Z]{3}$')
    cloud_consent: bool = False
    budget: str = Field(pattern=r'^\d+(\.\d+)?$', description='Exact decimal cost budget; no binary float')
    budget_currency: str = Field(pattern='^[A-Z]{3}$')

    @field_validator('economic_as_of', 'knowledge_as_of', 'requested_at')
    @classmethod
    def aware_time(cls, value):
        if value is not None:
            aware(value)
        return value

    @field_validator('budget')
    @classmethod
    def money(cls, value):
        exact(value)
        return value


class Usage(BaseModel):
    input_units: int = Field(ge=0)
    output_units: int = Field(ge=0)


class Attempt(BaseModel):
    key: str
    state: str
    called: bool


class ToolResult(BaseModel):
    name: Literal['financial_summary', 'attention_summary']
    result: dict


class AnalysisResponse(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['ANALYSIS_ONLY', 'UNAVAILABLE', 'REVIEW_REQUIRED']
    classification: Literal['AI_UNTRUSTED_ANALYSIS']
    analysis: str | None
    financial_writes: Literal[0]
    attempts: list[Attempt] = []
    usage: Usage | None = None
    cost: str | None = Field(default=None, pattern=r'^\d+(\.\d+)?$')
    cost_status: Literal['CALCULATED', 'UNKNOWN']
    cost_currency: str | None = None
    rate_card_version: str | None = None
    model_key: str | None = None
    provider: str | None = None
    model: str | None = None
    reason: str | None = None
    latency_ms: int | None = None
    tool_results: list[ToolResult] = []
    context_sha256: str
    output_sha256: str | None = None
    request_fingerprint: str
    requested_at: str
    redactions: int | None = None
    provider_live_observed_this_call: bool = False
    evidence_quality: str | None = None
    evidence_status: str | None = None
    economic_as_of: str | None = None
    knowledge_as_of: str | None = None
    truth_mode: str | None = None
    idempotent_replay: bool


class AnalysisEnvelope(BaseModel):
    data: AnalysisResponse


class InferenceCheckResponse(AnalysisResponse):
    inference_verified: bool
    synthetic_context_only: Literal[True]


class InferenceCheckEnvelope(BaseModel):
    data: InferenceCheckResponse


class ModelCapability(BaseModel):
    key: str
    provider: Literal['local', 'openai', 'compatible']
    model: str
    capabilities: list[Literal['explain_summary', 'read_tools']]
    configured: bool
    live: Literal[False]
    state: Literal['CONFIGURED_UNVERIFIED', 'NOT_CONFIGURED']


class CapabilityData(BaseModel):
    capability: Literal['ai.gateway']
    accounting_authority: Literal[False]
    financial_write_tools: Literal[False]
    cloud_default: Literal[False]
    models: list[ModelCapability]


class CapabilityEnvelope(BaseModel):
    data: CapabilityData


def create_s12_app(db, *, secret_root, allowed_origins, registry=None, secrets=None, external_gateway=None,
                   model_config_path=None, model_admin_ids=None):
    app = create_s11_app(db, secret_root=secret_root, allowed_origins=allowed_origins,
                         external_gateway=external_gateway)
    app.state.s12_service = S12ApplicationService(db, registry=registry, secrets=secrets)
    if secrets is None and os.getenv('PWOS_AI_CREDENTIAL_ROOT'):
        from src.ai_gateway.managed_secrets import ManagedModelSecrets
        app.state.s12_service.gateway.secrets = ManagedModelSecrets(os.environ['PWOS_AI_CREDENTIAL_ROOT'])
    app.state.s12_models = S12ModelService(app.state.s12_service,
        config_path=model_config_path or os.getenv('PWOS_AI_MODEL_CONFIG_FILE'),
        admin_ids=model_admin_ids if model_admin_ids is not None else
            [s.strip() for s in os.getenv('PWOS_AI_CONFIG_ADMIN_USER_IDS', '').split(',') if s.strip()])
    app.title = 'Private Wealth Manager Controlled AI Gateway'
    app.version = '1.0.0-rc29'
    app.state.candidate = 'PrivateWealthManager-1.0-RC29'
    router = APIRouter(prefix='/s12', tags=['Controlled AI analysis v1'])

    @router.get('/capabilities', response_model=CapabilityEnvelope)
    def capabilities(request: Request):
        request.app.state.s12_models.synchronize()
        return {'data': request.app.state.s12_service.gateway.capabilities()}

    @router.get('/models', response_model=ModelCatalogEnvelope)
    @router.get('/models/health', response_model=ModelCatalogEnvelope,
                description='Fresh bounded provider directory health, not proof of inference capability')
    def models(request: Request):
        return {'data': request.app.state.s12_models.catalog(str(request.state.identity['user_id']))}

    @router.post('/models/configuration', response_model=ModelCatalogEnvelope)
    def configure_models(payload: ModelCommand, request: Request):
        from src.api.errors import validation
        if payload.action == 'TASK_ROUTE' and (not payload.task or not payload.keys or len(set(payload.keys)) != len(payload.keys)):
            raise validation('Task and distinct enabled route keys required')
        try:
            return {'data': request.app.state.s12_models.configure(payload.model_dump(),
                actor=str(request.state.identity['user_id']), expected_revision=payload.expected_revision)}
        except (ValueError, KeyError, TypeError) as exc:
            raise validation('Invalid model configuration: ' + str(exc)) from None

    def connection_body(payload):
        # SecretStr is write-only: never serialize it into the registry, responses
        # or audit records, including on request validation errors.
        value = payload.model_dump(mode='json', exclude={'api_key', 'expected_revision'})
        for name in ('output_limit', 'context_bytes', 'timeout_seconds'):
            if value[name] is None:
                value.pop(name)
        value['api_key'] = payload.api_key.get_secret_value() if payload.api_key else None
        return value

    @router.post('/models/connections', response_model=ModelCatalogEnvelope)
    def save_connection(payload: SaveModelConnection, request: Request):
        from src.api.errors import validation
        try:
            return {'data': request.app.state.s12_models.save_connection(connection_body(payload),
                actor=str(request.state.identity['user_id']), expected_revision=payload.expected_revision)}
        except (ValueError, KeyError, TypeError):
            raise validation('Invalid connection settings; check endpoint, model and explicit cloud price/permission') from None

    @router.post('/models/connections/check', response_model=ModelConnectionCheckEnvelope)
    def check_connection(payload: ModelConnectionInput, request: Request):
        from src.api.errors import validation
        try:
            return {'data': request.app.state.s12_models.check_connection(connection_body(payload),
                actor=str(request.state.identity['user_id']))}
        except (ValueError, KeyError, TypeError):
            raise validation('Invalid or unsafe connection settings') from None

    @router.post('/models/{key}/test', response_model=InferenceCheckEnvelope)
    def inference_check(key: str, payload: InferenceCheckInput, request: Request,
                        idempotency_key: str = Header(alias='Idempotency-Key', min_length=8, max_length=128)):
        from src.application.services.model_inference_check import check_inference
        return {'data':check_inference(request.app.state.s12_models, key,
            actor=str(request.state.identity['user_id']), idempotency_key=idempotency_key,
            **payload.model_dump())}

    @router.post('/analysis', response_model=AnalysisEnvelope)
    def analysis(payload: AnalysisRequest, request: Request,
                 idempotency_key: str = Header(alias='Idempotency-Key', min_length=8, max_length=128)):
        identity = request.state.identity
        request.app.state.s12_models.synchronize()
        return {'data': request.app.state.s12_service.analyze(
            payload.model_dump(mode='json'), authorized_scope=identity['financial_scope'],
            actor=str(identity['user_id']), idempotency_key=idempotency_key)}

    app.include_router(router, responses=ERROR_RESPONSES)
    return app
