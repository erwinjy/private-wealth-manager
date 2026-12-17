import { useEffect, useRef, useState } from 'react'
import { operations, type Job, type Operation, type OperationsStatus, type Proof, type ProgressAccess } from '../api/operations'
import { qualifyLifecycleRequest } from '../api/operations-qualification'
import '../operations-control.css'

const terminal = new Set(['PASS', 'BLOCKED', 'ROLLED_BACK', 'ROLLBACK_FAILED', 'CANCELLED'])
const labels: Partial<Record<Operation, string>> = { 'check-update': '检查更新', 'download-update': '下载更新', 'package-verify': '签名 / SHA256 校验', backup: '更新前备份', 'restore-verify': '恢复点验证', upgrade: '一键升级', rollback: '一键回滚', test: '运行测试', 'health-check': '健康检查', 'integrity-check': '完整性检查', 'restart-service': '重启 PWOS 服务', 'evidence-collect': '收集 Evidence' }
function proofText(p: Proof | null) { return p ? `${p.result} · ${p.code}` : '尚无已验证证据' }

export function OperationsPage() {
  const [status, setStatus] = useState<OperationsStatus | null>(null)
  const [businessVersion, setBusinessVersion] = useState<string | null>(null)
  const [job, setJob] = useState<Job | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState<Operation | null>(null)
  const [uncertain, setUncertain] = useState<Parameters<typeof operations.submit>[0] | null>(null)
  const generation = useRef(0)
  const liveJob = useRef<string | null>(null)
  const progressAccess = useRef<ProgressAccess | null>(null)
  const submitting = useRef(false)
  const pendingTarget = useRef<{ operation: Operation; manifest: string | null } | null>(null)
  const statusReceivedAt = useRef(Number.NEGATIVE_INFINITY)
  function receiveStatus(value: OperationsStatus) {
    statusReceivedAt.current = performance.now()
    setStatus(value)
  }
  async function refresh() {
    const epoch = ++generation.current
    setBusinessVersion(null)
    void operations.businessVersion().then(value => {
      if (epoch === generation.current) setBusinessVersion(value)
    }).catch(() => { /* Unavailable stays explicit; never substitute the gateway version. */ })
    try {
      const value = await operations.status()
      if (epoch !== generation.current) return
      receiveStatus(value); setError('')
      if (value.current_job) { setJob(value.current_job); liveJob.current = value.current_job.job_id }
    } catch (e) {
      if (epoch === generation.current) {
        setError(e instanceof Error ? e.message : '运维服务不可用')
        setStatus(previous => previous ? { ...previous, operations_agent: 'OFFLINE', nas_status: 'UNAVAILABLE',
          can_operate: false, supported_commands: [], available_version: null, rollback_manifest_sha256: null,
          reason: 'OPERATIONS_STATUS_UNAVAILABLE' } : null)
      }
    }
  }
  useEffect(() => { void refresh(); return () => { generation.current++ } }, [])
  useEffect(() => {
    if (status?.operations_agent !== 'ONLINE' || status.nas_status !== 'UNVERIFIED' || status.current_job) return
    const epoch = generation.current
    let active = true
    const timer = window.setTimeout(() => {
      operations.status().then(value => {
        if (active && epoch === generation.current) { receiveStatus(value); setError('') }
      }).catch(e => {
        if (active && epoch === generation.current) {
          setError(e instanceof Error ? e.message : '运维状态核验暂不可读')
          setStatus(previous => previous ? { ...previous, operations_agent: 'OFFLINE', nas_status: 'UNAVAILABLE',
            can_operate: false, supported_commands: [], available_version: null, rollback_manifest_sha256: null } : null)
        }
      })
    }, 3000)
    return () => { active = false; window.clearTimeout(timer) }
  }, [status])
  useEffect(() => {
    if (!job || terminal.has(job.status)) return
    const id = job.job_id; let active = true
    const timer = window.setInterval(() => {
      const access = progressAccess.current
      const read = access?.job_id === id ? operations.progress(access) : operations.job(id)
      read.then(value => {
        if (!active || liveJob.current !== id) return
        setJob(value)
        if (terminal.has(value.status)) void refresh()
      }).catch(e => { if (active) setError(`进度暂不可读；不会把断连当作成功：${e instanceof Error ? e.message : '服务不可用'}`) })
    }, 2000)
    return () => { active = false; window.clearInterval(timer) }
  }, [job?.job_id, job?.status])

  async function run(operation: Operation, retry?: Parameters<typeof operations.submit>[0]) {
    if (submitting.current || (!retry && (!status?.can_operate || !status.supported_commands.includes(operation)))) return
    submitting.current = true
    setBusy(true); setPending(null); setError('')
    const shownManifest = operation === 'rollback' ? status?.rollback_manifest_sha256 ?? null
      : ['upgrade', 'download-update', 'update', 'deploy'].includes(operation) ? status?.available_version?.manifest_sha256 ?? null : null
    const manifest = pendingTarget.current?.operation === operation ? pendingTarget.current.manifest : shownManifest
    pendingTarget.current = null
    const request = retry ?? { operation, idempotency_key: crypto.randomUUID(), manifest_sha256: manifest, explicit_confirmation: true as const, reason: `PWOS 管理界面明确批准：${labels[operation] ?? operation}` }
    let accepted = false
    let dispatched = false
    try {
      if (!retry && ['upgrade', 'rollback'].includes(operation) && shownManifest !== request.manifest_sha256) {
        throw new Error('更新或回滚目标已变化，请重新查看并确认；本次没有提交新操作')
      }
      // A just-read catalog already leaves the server's admission margin.
      // Re-read aged displays, but do not introduce another business-API
      // dependency between a fresh approval and maintenance-safe submission.
      // Root still validates the original authority and exact intent on POST.
      if (!retry && ['upgrade', 'rollback'].includes(operation) &&
          performance.now() - statusReceivedAt.current >= 2000) {
        receiveStatus(await qualifyLifecycleRequest(operation, request.manifest_sha256))
      }
      dispatched = true
      const value = await operations.submit(request)
      accepted = true
      setUncertain(null)
      liveJob.current = value.job_id
      progressAccess.current = value.progress_access ?? null
      // A receipt is durable; a later failed status read is NOT a failed submit.
      setJob({ job_id: value.job_id, status: value.status, operation, phase: 0, total_phases: 1, error: null, automatic_rollback: false, events: [] })
      const current = value.progress_access ? await operations.progress(value.progress_access) : await operations.job(value.job_id); setJob(current)
      if (terminal.has(current.status)) void refresh()
    } catch (e) {
      if (!accepted && dispatched) setUncertain(request)
      setError(e instanceof Error ? e.message : '操作被安全拒绝')
    }
    finally { submitting.current = false; setBusy(false) }
  }
  const running = Boolean(job && !terminal.has(job.status))
  return <section className="ops-control">
    <p className="eyebrow">设置 / 系统</p><h1>运维与更新</h1>
    <p>在这里查看系统状态、备份和更新。任务由 NAS 安全执行，你无需操作终端。</p>
    {error && <p role="alert" className="ops-alert">{error}</p>}
    {!status && <p role="status">正在读取真实运维状态…</p>}
    {status && <>
      <dl className="ops-facts">
        <div><dt>当前业务版本</dt><dd>{businessVersion ?? '尚未核验业务版本'}</dd></div><div><dt>可用版本</dt><dd>{status.available_version?.release_id ?? '尚无已验证版本信息'}</dd></div>
        <div><dt>NAS 状态</dt><dd>{status.nas_status}</dd></div><div><dt>运维服务</dt><dd><span>{status.operations_agent}</span><small className="ops-agent-version">接入服务版本：{status.current_version}</small>{status.agent_version && <small className="ops-agent-version">运维运行时报告：{status.agent_version}</small>}</dd></div>
        <div><dt>上次备份</dt><dd>{proofText(status.last_backup)}</dd></div><div><dt>上次恢复验证</dt><dd>{proofText(status.last_restore_verification)}</dd></div>
        <div><dt>上次测试结果</dt><dd>{proofText(status.last_test_result)}</dd></div><div><dt>系统健康</dt><dd>{status.health}</dd></div>
      </dl>
      {status.operations_agent === 'ONLINE' && status.nas_status === 'UNVERIFIED' && !status.current_job && <p role="status">已连接运维服务，正在核验 NAS 运行状态和恢复点；核验完成前不能升级或回滚。</p>}
      {!status.can_operate && <p role="status" className="ops-alert">受限运维服务尚未就绪或当前账户未获授权。不会显示虚假的更新成功，也不会要求你执行终端命令。{status.reason && <span> 状态：{status.reason}</span>}</p>}
      {status.available_version && <p>发行签名已验证；下载后的 SHA256 仍须再次核验。签名通过不代表升级成功。</p>}
      <div className="ops-actions">{Object.entries(labels).map(([key, name]) => {
        const op = key as Operation; const needsManifest = ['upgrade', 'download-update', 'rollback'].includes(op)
        const boundManifest = op === 'rollback' ? status.rollback_manifest_sha256 : status.available_version?.manifest_sha256
        return <button key={op} disabled={busy || running || Boolean(uncertain) || !status.can_operate || !status.supported_commands.includes(op) || (needsManifest && !boundManifest)} onClick={() => {
          if (['upgrade', 'rollback', 'restart-service'].includes(op)) {
            pendingTarget.current = { operation: op, manifest: boundManifest ?? null }
            setPending(op)
          } else void run(op)
        }}>{name}</button>
      })}<button onClick={() => void refresh()} disabled={busy}>刷新状态</button></div>
      {uncertain && <section className="ops-alert" role="status"><p>请求结果尚未确认，不能据此宣布成功或发起新的升级。重试会保留同一幂等标识。</p><button disabled={busy} onClick={() => void run(uncertain.operation, uncertain)}>重试同一请求</button></section>}
      {pending && <section role="dialog" aria-label="批准高风险操作" className="ops-confirm"><h2>批准高风险操作</h2><p>{labels[pending]}将由受限执行层执行；升级必须先验证备份和恢复点，失败自动回退。不会覆盖用户业务数据。</p><button onClick={() => void run(pending)} disabled={busy}>确认授权</button><button onClick={() => setPending(null)}>取消</button></section>}
      {job && <section aria-live="polite"><h2>更新 / 运维进度</h2><p>{job.status} · {job.phase}/{job.total_phases}</p><progress max={job.total_phases || 1} value={job.phase} aria-label="运维进度"/><p>自动回滚：{job.automatic_rollback ? job.status : '未触发'}</p>{job.error && <p role="alert">{job.error}</p>}<ol>{job.events.map(event => <li key={event.seq}>{event.phase} — {event.result}{event.proof && <details><summary>Evidence</summary><code>{event.proof.sha256}</code></details>}</li>)}</ol></section>}
      <section><h2>运维历史</h2>{status.history.length ? <ul>{status.history.map(row => <li key={row.id}><code>{row.id}</code> — {row.status}{row.error && ` · ${row.error}`}</li>)}</ul> : <p>尚无运维记录，不使用旧版本测试结果替代。</p>}</section>
      <p>业务 Schema：{status.business_schema}。自定义数据、备份、Evidence、日志路径和 AI 配置必须保持。SSH 仅保留为真正故障下的 break-glass 通道。</p>
    </>}
  </section>
}
