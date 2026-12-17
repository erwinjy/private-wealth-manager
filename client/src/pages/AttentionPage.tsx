import { AlertTriangle, Scale } from 'lucide-react'
import { s04 } from '../api/client'
import { ResourceState, StatusBadge } from '../components/Status'
import { CutoffControls, useCutoff } from '../context/CutoffContext'
import { useRemoteResource } from '../hooks/useRemoteResource'
import { formatMoney, isDecimalString } from '../utils/money'

export function AttentionPage() {
  const { economicAsOf, knowledgeAsOf } = useCutoff(); const attention = useRemoteResource(() => s04.attention(economicAsOf, knowledgeAsOf || undefined), [economicAsOf, knowledgeAsOf]); const reconciliation = useRemoteResource(() => s04.reconciliation(economicAsOf, knowledgeAsOf || undefined), [economicAsOf, knowledgeAsOf])
  return <div className="page"><header className="page-title split"><div><span className="eyebrow">不知道，也是正式状态</span><h1>待处理中心</h1><p>矛盾、缺证、估算与待结算不会被隐藏或自动修复。</p></div><CutoffControls/></header><ResourceState state={attention.state} error={attention.error} onRetry={attention.refresh}/><section className={`recon-summary ${reconciliation.data?.obligation_reconciliation_holds ? 'holds' : 'broken'}`}><Scale/><div><span>Ledger / Subledger / Financial Truth</span><h2>{reconciliation.data?.obligation_reconciliation_holds ? '当前可对账' : '存在对账矛盾或证据缺口'}</h2><p>{isDecimalString(reconciliation.data?.value) ? formatMoney(reconciliation.data?.value) : '没有可安全呈现的汇总值'}</p></div>{reconciliation.data && <StatusBadge value={reconciliation.data.status}/>}</section>{reconciliation.data?.contradictions.map((item,index)=><div className="contract-inline" key={index}><AlertTriangle/>{String(item.reason ?? 'RECONCILIATION_CONTRADICTION')} · position {String(item.position_id ?? 'unknown')}</div>)}<div className="attention-list">{attention.data?.items.map((item, index) => <article key={`${item.kind}-${index}`}><AlertTriangle/><div><h3>{item.kind.replaceAll('_', ' ')}</h3><StatusBadge value={item.status}/><dl>{Object.entries(item.details).slice(0, 5).map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{typeof value === 'object' ? JSON.stringify(value) : String(value)}</dd></div>)}</dl></div></article>)}</div>{attention.data?.count === 0 && <p className="empty-copy">当前没有待处理事项。</p>}</div>
}
