import { AlertTriangle, CheckCircle2, CircleDashed, WifiOff } from 'lucide-react'
import type { SurfaceState } from '../api/types'

export function StatusBadge({ value, label }: { value: string; label?: string }) {
  const tone = /VERIFIED|READY|HEALTHY|CURRENT/.test(value) ? 'good' : /REVIEW|PARTIAL|ESTIMATED|PENDING|STALE|GAP|UNKNOWN/.test(value) ? 'warn' : 'muted'
  return <span className={`status-badge ${tone}`}>{label ?? value.replaceAll('_', ' ')}</span>
}

export function ResourceState({ state, error, onRetry }: { state: SurfaceState; error?: Error | null; onRetry?: () => void }) {
  if (state === 'LOADING' || state === 'INITIAL') return <div className="state-panel" role="status"><CircleDashed className="spin" />正在从本地财务核心读取…</div>
  if (state === 'ERROR') return <div className="state-panel error" role="alert"><AlertTriangle /><div><b>暂时无法读取</b><p>{error?.message ?? '本地服务不可用'}</p></div>{onRetry && <button onClick={onRetry}>重试</button>}</div>
  if (state === 'STALE' || state === 'OFFLINE_READONLY') return <div className="stale-banner" role="status"><WifiOff />本地服务暂不可达，保留上次已知视图；不可写入。{onRetry && <button onClick={onRetry}>重试</button>}</div>
  if (state === 'REFRESHING') return <div className="refreshing" role="status"><CircleDashed className="spin" />正在刷新</div>
  return null
}

export function ContractGap({ title, detail, stage }: { title: string; detail: string; stage: string }) {
  return <section className="contract-gap"><span className="eyebrow">S05_BACKEND_CONTRACT_GAP</span><h2>{title}</h2><p>{detail}</p><div className="gap-line"><AlertTriangle />此处不会创建占位数字、模拟会话或本地财务事实。</div><span className="stage-chip">计划阶段 · {stage}</span></section>
}

export function SuccessNote({ children }: { children: React.ReactNode }) { return <div className="success-note"><CheckCircle2 />{children}</div> }
