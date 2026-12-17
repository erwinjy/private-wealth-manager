import { useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'
import { s04 } from '../api/client'
import { ResourceState, StatusBadge } from '../components/Status'
import { CutoffControls, useCutoff } from '../context/CutoffContext'
import { useRemoteResource } from '../hooks/useRemoteResource'
import { formatMoney } from '../utils/money'

export function LedgerPage() {
  const { economicAsOf, knowledgeAsOf } = useCutoff()
  const [params] = useSearchParams()
  const account = params.get('account') || undefined
  return <LedgerView key={JSON.stringify([economicAsOf,knowledgeAsOf,account])} economicAsOf={economicAsOf} knowledgeAsOf={knowledgeAsOf} account={account}/>
}

function LedgerView({economicAsOf,knowledgeAsOf,account}:{economicAsOf:string;knowledgeAsOf:string;account?:string}) {
  const [page,setPage]=useState(1)
  const resource=useRemoteResource(()=>s04.ledger(economicAsOf,knowledgeAsOf||undefined,page,account),[economicAsOf,knowledgeAsOf,page,account])
  const data=resource.data
  const loading=resource.state==='LOADING'||resource.state==='REFRESHING'
  const totalPages=data?Math.max(1,Math.ceil(data.total/data.page_size)):1
  return <div className="page"><header className="page-title split"><div><span className="eyebrow">双时态账本 · 只读</span><h1>财务账本</h1><p>按业务发生时间和资料确认时间查看。金额保留原始精度。</p>{account&&<p>当前会计科目：{account}（银行账户与会计科目分别管理）</p>}</div><CutoffControls/></header><ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/><div className="ledger-table" role="table" aria-label="账本记录"><div className="ledger-head" role="row"><span>时间 / 类型</span><span>科目</span><span>金额</span><span>状态</span><span/></div>{data?.items.map(item=><Link className="ledger-row" role="row" key={item.entry_id} to={`/transactions/${item.transaction_id}`}><span><b>{item.effective_at}</b><small>{item.event_type}</small></span><span>{item.account_code}</span><span className="mono">{formatMoney(item.amount,item.currency)}</span><StatusBadge value={item.status}/><ArrowRight/></Link>)}</div>{data?.items.length===0&&<p className="empty-copy">当前截止条件下没有账本记录。</p>}{data&&<nav className="ai-toolbar" aria-label="账本分页"><button disabled={loading||page<=1} onClick={()=>setPage(p=>p-1)}>上一页</button><span role="status">第 {data.page} / {totalPages} 页，共 {data.total} 条</span><button disabled={loading||page>=totalPages} onClick={()=>setPage(p=>p+1)}>下一页</button></nav>}</div>
}
