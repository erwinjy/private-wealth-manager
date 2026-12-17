"""Closed commands and evidence contracts; never accept shell/SQL/host paths."""
from enum import Enum
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


class Operation(str, Enum):
    CHECK = 'check-update'
    DOWNLOAD = 'download-update'
    PREFLIGHT = 'preflight'
    TEST = 'test'
    AUDIT = 'self-audit'
    VERIFY = 'package-verify'
    BACKUP = 'backup'
    RESTORE = 'restore-verify'
    DEPLOY = 'deploy'
    UPDATE = 'update'
    UPGRADE = 'upgrade'
    MIGRATE = 'migration'
    RESTART = 'restart-service'
    HEALTH = 'health-check'
    INTEGRITY = 'integrity-check'
    ROLLBACK = 'rollback'
    LOGS = 'log-collect'
    EVIDENCE = 'evidence-collect'
    CLEANUP = 'cleanup-safe-artifacts'
    REBOOT_CHECKPOINT = 'reboot-checkpoint'
    RESUME = 'resume-after-reboot'


class Intent(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    operation: Operation
    idempotency_key: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{7,95}$')
    manifest_sha256: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    explicit_confirmation: Literal[True]
    reason: str = Field(min_length=1,max_length=256)

    @field_validator('explicit_confirmation',mode='before')
    @classmethod
    def strict_confirmation(cls,value):
        if type(value) is not bool or value is not True:raise ValueError('explicit boolean confirmation required')
        return value

    @field_validator('reason')
    @classmethod
    def meaningful_reason(cls,value):
        if not value.strip():raise ValueError('nonblank reason required')
        return value.strip()


class Proof(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    result: Literal['PASS','NOT_REQUIRED']
    code: str = Field(pattern=r'^[A-Z][A-Z0-9_]{1,95}$')
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')


class Refused(RuntimeError):
    def __init__(self,code):
        if not isinstance(code,str) or not code.replace('_','').isalnum() or not code.isupper():
            code='INTERNAL_FAIL_CLOSED'
        self.code=code
        super().__init__(code)


UPDATE_STEPS=('preflight','download','verify','backup','restore-verify','maintenance',
              'deploy','migration','restart-service','health-check','integrity-check')
MUTATING_STEPS={'maintenance','deploy','migration','restart-service','rollback'}
TERMINAL={'PASS','BLOCKED','ROLLED_BACK','ROLLBACK_FAILED','CANCELLED'}


def plan(operation):
    if operation in (Operation.UPDATE,Operation.UPGRADE,Operation.DEPLOY):return UPDATE_STEPS
    if operation is Operation.ROLLBACK:return ('rollback','health-check','integrity-check')
    if operation is Operation.BACKUP:return ('preflight','backup','restore-verify','health-check')
    if operation is Operation.RESTORE:return ('restore-verify',)
    if operation is Operation.RESTART:return ('preflight','restart-service','health-check','integrity-check')
    if operation is Operation.DOWNLOAD:return ('preflight','download','verify')
    if operation is Operation.MIGRATE:raise Refused('STANDALONE_MIGRATION_FORBIDDEN')
    return (operation.value,)
