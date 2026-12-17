import { useState } from 'react'
import { Link,useParams } from 'react-router-dom'
import { request } from '../api/client'
import { ResourceState,StatusBadge } from '../components/Status'
import { CutoffControls,useCutoff } from '../context/CutoffContext'
import { useRemoteResource } from '../hooks/useRemoteResource'
import { formatMoney } from '../utils/money'
interface Product {ordinal:number;name:string;account_name:string;group_name:string;value:string|null;source_value:string|null;bucket:string;asset_class:string;style:string;risk_level:string;note:string;amount_status:string;classification_status:string;confidence:string;lookthrough:{name:string;value:string|null;amount_status:string}[]}
interface PortfolioData {module_id:string;title:string;status:string;items:Product[];next_cursor:number|null;evidence_id:number|null;snapshot_date:string|null;source_file_sha256:string|null;amount:string|null;amount_status:string;classification_status:string;date_precision:'DAY';economic_as_of:string;knowledge_as_of:string|null}
const modules=[['cash_management','现金与短期资金'],['equity_portfolio','权益基金'],['bond_portfolio','债券投资'],['gold','黄金配置'],['goal_retirement','退休资产']] as const
export function PortfolioLinks(){return <nav className="editorial-links" aria-label="投资穿透分类">{modules.map(([id,title])=><Link key={id} to={`/portfolio/${id}`}>{title}明细</Link>)}</nav>}
export function PortfolioPage(){
  const module=useParams().moduleId??'',{economicAsOf,knowledgeAsOf}=useCutoff()
  const identity=`${module}|${economicAsOf}|${knowledgeAsOf}`
  const [paging,setPaging]=useState<{identity:string;cursor:number;evidence:number|null}>({identity,cursor:0,evidence:null})
  const page=paging.identity===identity?paging:{identity,cursor:0,evidence:null}
  const resource=useRemoteResource(async()=>{
    if(!modules.some(([id])=>id===module))throw Error('未知投资分类')
    const params=new URLSearchParams({economic_as_of:economicAsOf,limit:'50',cursor:String(page.cursor)})
    if(knowledgeAsOf)params.set('knowledge_as_of',knowledgeAsOf)
    if(page.evidence!==null)params.set('evidence_id',String(page.evidence))
    const result=await request<PortfolioData>(`/client/portfolio/${module}?${params}`)
    if(!Array.isArray(result.items)||result.module_id!==module)throw Error('无效穿透读模型')
    return result
  },[identity,page.cursor,page.evidence])
  const data=resource.state==='READY'?resource.data:null
  return <div className="page module-read-page"><header className="page-title split"><div><span className="eyebrow">来源证据 → 组合 → 具体产品</span><h1>{modules.find(([id])=>id===module)?.[1]??'投资明细'}</h1><p>复用原有穿透分类；估计金额不升级为已核验持仓。日期级快照只在该日完整结束后可见，缺少证据不补数字。</p></div><CutoffControls/></header><PortfolioLinks/><ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/>
    {data&&<><section className="plain-detail"><StatusBadge value={data.status}/><dl><div><dt>该类证据金额（不是本页合计）</dt><dd>{formatMoney(data.amount,'CNY')}</dd></div><div><dt>金额 / 分类质量</dt><dd>{data.amount_status} / {data.classification_status}</dd></div><div><dt>证据日期 / 精度</dt><dd>{data.snapshot_date??'UNKNOWN'} / {data.date_precision}</dd></div><div><dt>来源 SHA256</dt><dd>{data.source_file_sha256??'UNKNOWN'}</dd></div></dl>{data.status==='UNAVAILABLE'&&<p>当前截止范围内没有组合来源证据；没有将未知持仓显示为零。</p>}</section>
      <div className="module-records">{data.items.map(product=><article key={`${data.evidence_id}:${product.ordinal}`}><header><h2>{product.name}</h2><StatusBadge value={product.amount_status}/></header><p>{product.account_name} → {product.group_name} → {product.bucket}</p><dl><div><dt>来源产品金额</dt><dd>{formatMoney(product.source_value,'CNY')}</dd></div><div><dt>归入本类金额</dt><dd>{formatMoney(product.value,'CNY')}</dd></div><div><dt>资产类型 / 分类质量</dt><dd>{product.asset_class} / {product.classification_status}</dd></div><div><dt>风格 / 风险</dt><dd>{product.style||'UNKNOWN'} / {product.risk_level||'UNKNOWN'}</dd></div><div><dt>置信度</dt><dd>{product.confidence}</dd></div></dl>{product.note&&<p>{product.note}</p>}{product.lookthrough.length>0&&<><h3>区域穿透</h3><dl>{product.lookthrough.map((region,index)=><div key={index}><dt>{region.name}</dt><dd>{formatMoney(region.value,'CNY')} · {region.amount_status}</dd></div>)}</dl></>}</article>)}</div>
      <nav aria-label="穿透明细分页"><button disabled={page.cursor===0} onClick={()=>setPaging({identity,cursor:0,evidence:null})}>首批产品</button><button disabled={data.next_cursor===null} onClick={()=>setPaging({identity,cursor:data.next_cursor??0,evidence:data.evidence_id})}>更多产品</button></nav></>}
  </div>
}
