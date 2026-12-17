import { operationsRequest, boundedOperationsJson } from './operations-control-plane'
import { request } from './client'

export type Operation = 'check-update' | 'download-update' | 'preflight' | 'test' | 'self-audit' | 'package-verify' | 'backup' | 'restore-verify' | 'deploy' | 'update' | 'upgrade' | 'migration' | 'restart-service' | 'health-check' | 'integrity-check' | 'rollback' | 'log-collect' | 'evidence-collect' | 'cleanup-safe-artifacts' | 'reboot-checkpoint' | 'resume-after-reboot'
export type Proof = { result: 'PASS' | 'NOT_REQUIRED'; code: string; sha256: string }
export type Job = { job_id: string; status: string; phase: number; total_phases: number; error: string | null; operation: Operation; automatic_rollback: boolean; events: { seq: number; phase: string; result: string; proof: Proof | null }[] }
export type ProgressAccess = { job_id: string; endpoint: string; token: string; expires_at_epoch: number; read_only: true }
export type OperationsStatus = {
  current_version: string; agent_version?: string | null; available_version: { release_id: string; manifest_sha256: string; signature_verified: true } | null
  rollback_manifest_sha256?: string | null
  nas_status: 'VERIFIED' | 'UNVERIFIED' | 'UNAVAILABLE'; operations_agent: 'ONLINE' | 'OFFLINE' | 'NOT_CONFIGURED'
  can_operate: boolean; supported_commands: string[]; last_backup: Proof | null; last_restore_verification: Proof | null; last_test_result: Proof | null
  health: 'PASS' | 'FAIL' | 'UNVERIFIED'; current_job: Job | null; history: { id: string; status: string; phase: number; error: string | null }[]
  normal_user_shell_required: false; break_glass_only: true; business_schema: 14; reason: string | null
}

export const operations = {
  businessVersion: async (): Promise<string> => {
    const value = await request<unknown>('/version', { signal: AbortSignal.timeout(10000) })
    const version = value !== null && typeof value === 'object' && 'application_version' in value ? value.application_version : null
    if (typeof version !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._+-]{0,95}$/.test(version)) {
      throw new Error('业务版本响应无效，不能用运维接入版本代替')
    }
    return version
  },
  status: () => operationsRequest<OperationsStatus>('/admin/operations', {}, true),
  submit: (body: { operation: Operation; idempotency_key: string; manifest_sha256: string | null; explicit_confirmation: true; reason: string }) => operationsRequest<{ job_id: string; replayed: boolean; status: string; progress_access?: ProgressAccess | null }>('/admin/operations', { method: 'POST', body: JSON.stringify(body) }),
  job: (id: string) => operationsRequest<Job>(`/admin/operations/jobs/${encodeURIComponent(id)}`),
  progress: async (access: ProgressAccess): Promise<Job> => {
    const url = new URL(access.endpoint)
    if (!/^[a-f0-9]{32}$/.test(access.job_id) || access.read_only !== true ||
        url.protocol !== 'https:' || url.hostname !== window.location.hostname ||
        url.username || url.password || url.search || url.hash ||
        url.pathname !== `/operations/progress/${access.job_id}` ||
        !Number.isInteger(access.expires_at_epoch) || access.expires_at_epoch <= Date.now() / 1000 ||
        !/^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(access.token) || access.token.length > 2048) {
      throw new Error('维护进度凭据无效或已过期；不会把断连当作成功')
    }
    // A separate ONE-job read capability, never the login cookie/CSRF/root key.
    // Keep it in memory only, never URLs, storage, console output or redirects.
    const response = await fetch(url.href, { method: 'GET', credentials: 'omit', cache: 'no-store',
      redirect: 'error', referrerPolicy: 'no-referrer', signal: AbortSignal.timeout(10000),
      headers: { Authorization: `Bearer ${access.token}` } })
    if (!response.ok) throw new Error(`维护进度暂不可读（${response.status}）；请稍后重试`)
    const payload = await boundedOperationsJson(response, 65536)
    const value = payload?.data as Job | undefined
    if (!value || value.job_id !== access.job_id ||
        !['QUEUED','RUNNING','RECOVERY_REQUIRED','PASS','BLOCKED','ROLLED_BACK','ROLLBACK_FAILED','CANCELLED'].includes(value.status) ||
        !Number.isInteger(value.phase) || !Number.isInteger(value.total_phases) ||
        value.phase < 0 || value.total_phases < 1 || value.total_phases > 64 || value.phase > value.total_phases ||
        !Array.isArray(value.events) || value.events.length > 512 ||
        typeof value.operation !== 'string' || value.operation.length > 64 ||
        typeof value.automatic_rollback !== 'boolean' ||
        !(value.error === null || (typeof value.error === 'string' && value.error.length <= 256)) ||
        (value.status === 'PASS' && value.phase !== value.total_phases) ||
        value.events.some(event => !event || !Number.isInteger(event.seq) || event.seq < 1 ||
          typeof event.phase !== 'string' || event.phase.length > 128 ||
          typeof event.result !== 'string' || event.result.length > 64 ||
          !(event.proof === null || (event.proof && ['PASS','NOT_REQUIRED'].includes(event.proof.result) &&
            typeof event.proof.code === 'string' && event.proof.code.length <= 128 &&
            typeof event.proof.sha256 === 'string' && /^[a-f0-9]{64}$/.test(event.proof.sha256)))) ||
        new Set(value.events.map(event => event.seq)).size !== value.events.length) {
      throw new Error('维护进度响应不符合任务合同')
    }
    return value
  },
}
