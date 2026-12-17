import { ArrowRight, Landmark } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import { useState } from 'react'
import { accountOperations } from '../api/accounts'
import { AccountEditor } from '../components/AccountEditor'
import { FirstMemberDeclaration } from '../components/FirstMemberDeclaration'
import { ResourceState, StatusBadge } from '../components/Status'
import { useRemoteResource } from '../hooks/useRemoteResource'

function scopeLabel(scope: string) { return /^household:[^\s]+$/.test(scope) ? '当前家庭' : scope === 'personal' ? '个人' : '归属待核对' }

export function AccountsPage() {
  const [cursor,setCursor]=useState(0); const resource = useRemoteResource(() => accountOperations.page(cursor), [cursor])
  return <div className="page"><header className="page-title"><span className="eyebrow">银行与支付平台</span><h1>账户</h1><p>添加你使用的银行卡、支付宝等账户，方便整理账单和图片。这里登记账户资料，余额需通过账单等资料核对。</p></header><FirstMemberDeclaration onCreated={resource.refresh}/><AccountEditor onSaved={resource.refresh}/><ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/><div className="account-list">{resource.state==='READY'&&resource.data?.items.map((account) => <Link key={account.id} to={`/accounts/${account.id}`} className="account-row"><span className="round-icon"><Landmark/></span><div><b>{account.name}</b><small>{account.platform} · {account.account_type} · {account.currency}</small></div><StatusBadge value={account.quality} label={account.quality==='UNKNOWN'?'余额未核验':undefined}/><span>{scopeLabel(account.scope)}</span><ArrowRight/></Link>)}</div>{resource.data?.items.length === 0 && <p className="empty-copy">没有符合范围的账户。</p>}<nav aria-label="账户分页"><button disabled={cursor===0} onClick={()=>setCursor(0)}>首批账户</button><button disabled={resource.state!=='READY'||resource.data?.next_cursor==null} onClick={()=>setCursor(resource.data?.next_cursor??0)}>更多账户</button></nav></div>
}

export function AccountDetailPage() {
  const { accountId } = useParams(); const id=Number(accountId); const resource = useRemoteResource(() => Number.isSafeInteger(id)&&id>0?accountOperations.detail(id):Promise.reject(Error('找不到该账户')), [id]); const account=resource.state==='READY'?resource.data:null
  return <div className="page"><ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/>{account && <><header className="page-title"><span className="eyebrow">账户 #{account.id}</span><h1>{account.name}</h1><p>{account.platform} · {account.institution_type}</p></header><section className="plain-detail"><dl><div><dt>类型</dt><dd>{account.account_type}</dd></div><div><dt>归属 / 范围</dt><dd>成员 #{account.owner_id} / {scopeLabel(account.scope)}</dd></div><div><dt>币种</dt><dd>{account.currency}</dd></div><div><dt>别名</dt><dd>{account.alias||'未填写'}</dd></div><div><dt>备注</dt><dd>{account.note||'未填写'}</dd></div></dl><p className="unavailable-note">账户已登记。余额需导入账单等资料后核对，不能仅凭账户资料确定。</p><Link className="text-link" to="/ledger">打开家庭财务账本（全部账户） →</Link></section><AccountEditor key={account.metadata_fingerprint} account={account} onSaved={resource.refresh}/></>}</div>
}
