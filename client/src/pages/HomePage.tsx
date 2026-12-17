import { useSearchParams } from 'react-router-dom'
import { AlertTriangle, RefreshCw, ShieldCheck } from 'lucide-react'
import { s04 } from '../api/client'
import { ResourceState, StatusBadge } from '../components/Status'
import { WealthDetail, WealthMap, wealthNodes, type WealthKey } from '../components/WealthMap'
import { modules } from '../api/modules'
import { CutoffControls, useCutoff } from '../context/CutoffContext'
import { useRemoteResource } from '../hooks/useRemoteResource'
import { formatMoney } from '../utils/money'

export function HomePage() {
  const { economicAsOf, knowledgeAsOf } = useCutoff()
  const [params, setParams] = useSearchParams()
  const requested = params.get('node')
  const keys = wealthNodes.map(node => node.key)
  const selected: WealthKey = keys.includes(requested as WealthKey) ? requested as WealthKey : 'cash'
  const setSelected = (key: WealthKey) => setParams((previous)=>{ const next=new URLSearchParams(previous);next.set('node',key);return next },{replace:true})
  const resource = useRemoteResource(() => s04.familyWealth(economicAsOf, knowledgeAsOf || undefined), [economicAsOf, knowledgeAsOf])
  const members = useRemoteResource(async () => {
    const result = await modules.members(economicAsOf, knowledgeAsOf, 0)
    if (!Array.isArray(result.items) || !('next_cursor' in result) || result.items.length > 50 || result.items.some(member => typeof member.display_name !== 'string' || !member.display_name.trim() || member.display_name.length > 256 || typeof member.relation_type !== 'string')) throw new Error('成员资料不完整')
    return { ...result, cutoffIdentity: `${economicAsOf}|${knowledgeAsOf}` }
  }, [economicAsOf, knowledgeAsOf])
  const currentMembers = members.state === 'READY' && members.data?.cutoffIdentity === `${economicAsOf}|${knowledgeAsOf}`
  return <div className="page home-page"><section className="hero"><div className="wealth-heading"><h1>家庭财富全景</h1><span className="net-worth-label">家庭净资产（元）</span>{resource.data ? <div className="net-worth"><strong>{formatMoney(resource.data.net_worth)}</strong><StatusBadge value={resource.data.data_quality}/></div> : <div className="net-worth skeleton"/>}<p className="wealth-subtitle">让财富守护生活，也让每一份事实有据可循。</p></div><div className="hero-tools"><CutoffControls/><button className="icon-button" onClick={resource.refresh} aria-label="刷新财富视图"><RefreshCw/></button></div></section>
    <ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/>
    {resource.data && <><div className="truth-ribbon"><span><ShieldCheck/>来源：{resource.data.provenance.source}</span><span>真值模式：{resource.data.provenance.truth_mode.replaceAll('_', ' ')}</span>{resource.data.attention_required && <span className="attention"><AlertTriangle/>存在待核对项目</span>}</div><WealthMap data={resource.data} selected={selected} onSelect={setSelected} members={currentMembers ? members.data?.items : undefined} membersState={currentMembers ? 'READY' : members.state === 'ERROR' ? 'ERROR' : 'UNKNOWN'}/>{currentMembers && members.data?.next_cursor != null && <p className="muted-copy">成员摘要仅展示当前第一页；完整关系请进入家庭页分页查看。</p>}<WealthDetail data={resource.data} selected={selected}/></>}
  </div>
}
