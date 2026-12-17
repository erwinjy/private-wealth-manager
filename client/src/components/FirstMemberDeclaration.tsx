import { useRef, useState, type FormEvent } from 'react'
import { request } from '../api/client'
import { planningCommands } from '../api/planningCommands'
import { useRemoteResource } from '../hooks/useRemoteResource'
import { declarationIdentity, declarationTime, localDateTime } from '../utils/declaration'
import { useRefreshCurrent } from '../context/CutoffContext'

interface Preview {fingerprint:string;code:string;display_name:string;effective_at:string;recorded_at:string;evidence_quality:'MANUAL_CONFIRMED';is_financial_truth:false}
interface Result {person_id:number;relationship_id:number;audit_id:number;replayed:boolean;evidence_quality:'MANUAL_CONFIRMED';is_financial_truth:false}

export function FirstMemberDeclaration({onCreated}:{onCreated:()=>void}) {
  const refreshCurrent=useRefreshCurrent()
  const people=useRemoteResource(()=>planningCommands.people(),[])
  const [open,setOpen]=useState(false),[name,setName]=useState(''),[effective,setEffective]=useState(localDateTime)
  const [identifiers] = useState(() => ({code:declarationIdentity('member'),idempotency_key:declarationIdentity('first')}))
  const [preview,setPreview]=useState<{intent:Record<string,string>;result:Preview}|null>(null)
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[success,setSuccess]=useState('')
  const [uncertain,setUncertain]=useState(false)
  const lock=useRef(false)
  async function prepare(event:FormEvent){
    event.preventDefault();if(lock.current||uncertain)return
    if(!name.trim()){setError('请填写姓名或称呼。');return}
    let effectiveAt:string
    try {effectiveAt=declarationTime(effective)} catch(e){setError((e as Error).message);return}
    const intent={...identifiers,display_name:name.trim(),effective_at:effectiveAt,recorded_at:new Date().toISOString(),
      source_reference:'用户在家庭成员表单手动确认',reason:'首次建立家庭成员'}
    lock.current=true;setBusy(true);setError('')
    try{
      const result=await request<Preview>('/client/first-member/preview',{method:'POST',body:JSON.stringify(intent)})
      if(result.is_financial_truth!==false||result.evidence_quality!=='MANUAL_CONFIRMED'
        ||!/^[a-f0-9]{64}$/.test(result.fingerprint)||result.code!==intent.code
        ||result.display_name!==intent.display_name)throw Error('unexpected initial member contract')
      setPreview({intent,result})
    }catch{setError('无法建立首次成员预览。请核查当前家庭是否已有成员及确认字段；未创建成员。')}
    finally{lock.current=false;setBusy(false)}
  }
  async function confirm(){
    if(!preview||lock.current||uncertain)return
    lock.current=true;setBusy(true);setError('')
    try{
      const result=await request<Result>('/client/first-member/confirm',{method:'POST',body:JSON.stringify({...preview.intent,fingerprint:preview.result.fingerprint,explicit_confirmation:true})})
      if(result.is_financial_truth!==false||result.evidence_quality!=='MANUAL_CONFIRMED')throw Error('unexpected initial member result')
      setSuccess('家庭成员已建立。接下来可以为这位成员添加账户。如果正在查看过去的资料，请点“回到现在”查看新成员。')
      refreshCurrent();people.refresh();onCreated()
    }catch{setUncertain(true);setError('暂时无法确认是否保存成功。请先刷新家庭成员列表核查，避免重复添加。')}
    finally{lock.current=false;setBusy(false)}
  }
  if(success)return <section className="declaration-editor"><p role="status">{success}</p></section>
  if(!people.data||people.state==='ERROR'||!Array.isArray(people.data.items)
    ||people.data.items.length>0||people.data.next_cursor!==null)return null
  if(!open)return <section className="declaration-editor"><p>欢迎使用！先添加一位家庭成员，之后就能为他/她整理账户和资产。</p><button type="button" onClick={()=>{setEffective(localDateTime());setOpen(true)}}>建立首位家庭成员</button></section>
  return <section className="declaration-editor" aria-label="首次成员建立"><header><h2>建立首位家庭成员</h2><button disabled={busy} onClick={()=>setOpen(false)}>关闭首次建立</button></header>
    <p>首位成员代表你自己。姓名可以用“我”或日常称呼，之后添加配偶、父母或孩子。建立成员不会改变任何余额。</p>
    {preview?<div className="declaration-review"><h3>核对成员信息</h3><dl><div><dt>姓名或称呼</dt><dd>{preview.intent.display_name}</dd></div><div><dt>身份</dt><dd>我（首位成员）</dd></div><div><dt>从什么时候开始记录</dt><dd>{new Date(preview.intent.effective_at).toLocaleString()}</dd></div></dl>
      <details><summary>查看登记凭据</summary><p>编号：{preview.intent.code}</p><p>本次请求：{preview.intent.idempotency_key}</p><p>确认时间：{new Date(preview.intent.recorded_at).toLocaleString()}</p></details>
      <button disabled={busy||uncertain} onClick={()=>setPreview(null)}>返回修改首位成员</button><button disabled={busy||uncertain} onClick={confirm}>确认建立首位成员</button>
    </div>:<form onSubmit={prepare}><label>姓名或称呼<input required maxLength={128} placeholder="例如：我、小林" value={name} onChange={e=>setName(e.target.value)}/></label><label>从什么时候开始记录<input required type="datetime-local" step="1" value={effective} onChange={e=>setEffective(e.target.value)}/></label><p>默认从本次建档开始。只有需要补录以前的家庭关系时才修改日期，系统会自动记录这次确认的时间。</p><button disabled={busy||uncertain} type="submit">预览成员信息</button></form>}
    {error&&<p role="alert">{error}</p>}
  </section>
}
