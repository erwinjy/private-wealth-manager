import { useRef, useState, type FormEvent } from 'react'
import { accountOperations, type AccountMetadata, type AccountPreview } from '../api/accounts'
import { planningCommands } from '../api/planningCommands'
import { useRemoteResource } from '../hooks/useRemoteResource'
import { declarationIdentity } from '../utils/declaration'

const common=[['name','账户名称'],['alias','显示别名（可留空）'],['note','备注（可留空）'],
  ['source_reference','资料来源或补充说明'],['reason','登记或修改原因']] as const
const kinds=[['银行卡','银行'],['电子钱包','理财平台'],['证券账户','证券公司'],['现金账户','其他'],['其他','待分类']] as const
const currencies:Record<string,string>={CNY:'人民币（CNY）',USD:'美元（USD）',HKD:'港币（HKD）',EUR:'欧元（EUR）',JPY:'日元（JPY）',GBP:'英镑（GBP）',AUD:'澳元（AUD）',CAD:'加元（CAD）',SGD:'新加坡元（SGD）'}

export function AccountEditor({account,onSaved}:{account?:AccountMetadata;onSaved:()=>void}) {
  const [open,setOpen]=useState(false),[cursor,setCursor]=useState(0)
  const people=useRemoteResource(()=>planningCommands.people(cursor),[cursor])
  const [values,setValues]=useState<Record<string,string>>(():Record<string,string>=>({account_type:'银行卡',currency:'CNY',source_reference:'本人手动核对账户归属',reason:account?'修改账户显示信息':'首次登记账户',...(account?{name:account.name,alias:account.alias??'',note:account.note}:{})}))
  const [requestKey]=useState(()=>declarationIdentity('account'))
  const [preview,setPreview]=useState<{intent:Record<string,unknown>;result:AccountPreview}|null>(null)
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[success,setSuccess]=useState(''),[uncertain,setUncertain]=useState(false)
  const lock=useRef(false)
  const label=account?'修改账户显示信息':'新建账户'
  const change=(key:string,value:string)=>setValues(old=>({...old,[key]:value}))
  const soleOwner=cursor===0&&people.state==='READY'&&people.data?.items.length===1&&people.data.next_cursor===null?people.data.items[0]:null
  const ownerId=values.owner_id??(soleOwner?String(soleOwner.id):'')
  const platform=values.account_type==='现金账户'?'现金':(values.platform??'').trim()
  const suggestedName=platform?(values.account_type==='现金账户'?'我的现金':`${platform} · ${values.account_type}`):''
  async function prepare(event:FormEvent){
    event.preventDefault();if(lock.current||uncertain)return
    const intent:Record<string,unknown>=Object.fromEntries(common.map(([key])=>[key,(values[key]??'').trim()]))
    intent.idempotency_key=requestKey
    intent.recorded_at=new Date().toISOString()
    intent.operation=account?'RENAME':'CREATE'
    if(account){intent.account_id=account.id;intent.expected_state=account.metadata_fingerprint}
    else{
      const owner=Number(ownerId)
      if(!Number.isSafeInteger(owner)||!people.data?.items.some(person=>person.id===owner)){setError('请选择当前家庭的正式成员。');return}
      intent.owner_id=owner
      const kind=kinds.find(([type])=>type===values.account_type)
      if(!kind||!platform){setError('请选择账户类型，并填写银行或平台名称。');return}
      intent.name=(values.name??'').trim()||suggestedName
      intent.platform=platform;intent.institution_type=kind[1];intent.account_type=kind[0];intent.currency=values.currency
    }
    lock.current=true;setBusy(true);setError('')
    try{const result=await accountOperations.preview(intent);if(result.is_financial_truth!==false||!/^[a-f0-9]{64}$/.test(result.fingerprint))throw Error('invalid preview');setPreview({intent,result})}
    catch{setError('未生成预览。请检查所有权、必填字段或账户是否已被其他窗口修改。没有写入账户。')}
    finally{lock.current=false;setBusy(false)}
  }
  async function confirm(){
    if(!preview||lock.current||uncertain)return
    lock.current=true;setBusy(true);setError('')
    try{const result=await accountOperations.confirm(preview.intent,preview.result.fingerprint);if(result.is_financial_truth!==false)throw Error('invalid result');setSuccess('账户已保存，可以用来接收和整理账单图片。没有创建余额或交易。');onSaved()}
    catch{setUncertain(true);setError('未获得成功确认。请刷新核查原请求标识，不要换标识重复创建；本页不会自动重发。')}
    finally{lock.current=false;setBusy(false)}
  }
  if(!open)return <button className="declaration-open" onClick={()=>setOpen(true)}>{label}</button>
  return <section className="declaration-editor" aria-label={label}><header><h2>{label}</h2><button disabled={busy} onClick={()=>setOpen(false)}>关闭账户编辑</button></header>
    <p>{account?'修改你在软件中看到的名称或备注。':'先选账户类型，再填银行或平台名称即可。'}不用填写卡号、密码或余额。</p>
    {success?<p role="status">{success}</p>:preview?<div className="declaration-review"><h3>核对账户信息</h3><dl>{Object.entries(preview.intent).filter(([key,value])=>!['expected_state','idempotency_key','recorded_at','operation','account_id','institution_type','source_reference','reason'].includes(key)&&value!=='').map(([key,value])=><div key={key}><dt>{common.find(([name])=>name===key)?.[1]??({owner_id:'属于谁',platform:'银行或平台名称',account_type:'账户类型',currency:'币种'}[key]??key)}</dt><dd>{key==='owner_id'?people.data?.items.find(person=>person.id===value)?.display_name:key==='currency'?currencies[String(value)]??String(value):String(value)}</dd></div>)}</dl><details><summary>查看登记凭据</summary><p>来源：{String(preview.intent.source_reference)}</p><p>原因：{String(preview.intent.reason)}</p><p>本次请求：{String(preview.intent.idempotency_key)}</p><p>确认时间：{new Date(String(preview.intent.recorded_at)).toLocaleString()}</p></details><button disabled={busy||uncertain} onClick={()=>setPreview(null)}>返回修改账户</button><button disabled={busy||uncertain} onClick={confirm}>确认保存账户信息</button></div>:<form onSubmit={prepare}>
      {!account&&<>{soleOwner?<p>属于：{soleOwner.display_name}</p>:<label>属于谁<select required value={ownerId} onChange={e=>change('owner_id',e.target.value)}><option value="">请选择家庭成员</option>{people.data?.items.map(person=><option key={person.id} value={person.id}>{person.display_name}</option>)}</select></label>}{people.state==='READY'&&people.data?.items.length===0&&<p>请先到“家庭”添加你自己，再回来创建账户。</p>}{(cursor>0||people.data?.next_cursor!=null)&&<div className="selector-pagination"><button type="button" disabled={!cursor} onClick={()=>{setCursor(0);change('owner_id','')}}>返回前面的成员</button><button type="button" disabled={people.data?.next_cursor==null} onClick={()=>{setCursor(people.data?.next_cursor??0);change('owner_id','')}}>查看其他成员</button></div>}
      <label>这是什么账户<select value={values.account_type} onChange={e=>change('account_type',e.target.value)}>{kinds.map(([type])=><option key={type}>{type}</option>)}</select></label>
      {values.account_type!=='现金账户'&&<label>银行或平台名称<input required placeholder="例如：招商银行、支付宝" maxLength={120} value={values.platform??''} onChange={e=>change('platform',e.target.value)}/></label>}
      <p>币种：{currencies[values.currency]}。需要外币时可展开“更多选项”。</p></>}
      {account&&<label>账户名称<input required maxLength={128} value={values.name??''} onChange={e=>change('name',e.target.value)}/></label>}
      <details><summary>更多选项（可不填）</summary>
        {!account&&<><label>账户名称（可不填）<input maxLength={128} placeholder={suggestedName||'填银行或平台后自动命名'} value={values.name??''} onChange={e=>change('name',e.target.value)}/></label><p>有多个同银行账户时，可起名为“工资卡”“日常储蓄”等。</p><label>币种<select aria-label="币种" value={values.currency} onChange={e=>change('currency',e.target.value)}>{Object.entries(currencies).map(([code,text])=><option key={code} value={code}>{text}</option>)}</select></label></>}
        {common.filter(([key])=>key==='alias'||key==='note').map(([key,text])=><label key={key}>{text}<input maxLength={key==='note'?1024:128} value={values[key]??''} onChange={e=>change(key,e.target.value)}/></label>)}
      </details>
      <button type="submit" disabled={busy||uncertain||(!account&&(!people.data||people.state==='ERROR'))}>预览账户信息</button></form>}
    {error&&<p role="alert">{error}</p>}
  </section>
}
