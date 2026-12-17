import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { planningCommands, decimalInput, type OperationKind } from '../api/planningCommands'
import { useRemoteResource } from '../hooks/useRemoteResource'
import { declarationIdentity, declarationTime, localDateTime } from '../utils/declaration'
import { useRefreshCurrent } from '../context/CutoffContext'

type Field = { name: string; label: string; type?: string; options?: string[]; money?: boolean; optional?: boolean }
export const declarationLabels: Record<OperationKind, string> = { goal: '登记目标', budget: '登记预算', member: '登记成员', insurance: '登记保险' }
const fields: Record<OperationKind, Field[]> = {
  goal: [{name:'goal_key',label:'目标唯一标识'}, {name:'title',label:'目标名称'}, {name:'goal_type',label:'目标类型'}, {name:'target_amount',label:'目标金额',money:true}, {name:'target_date',label:'目标日期',type:'date'}],
  budget: [{name:'budget_key',label:'预算唯一标识'}, {name:'category',label:'预算类别'}, {name:'flow_kind',label:'计划方向',options:['INCOME','EXPENSE']}, {name:'monthly_amount',label:'月度金额',money:true}, {name:'start_month',label:'开始月份',type:'month'}, {name:'end_month',label:'结束月份',type:'month'}],
  member: [{name:'code',label:'成员唯一标识'}, {name:'display_name',label:'成员名称'}, {name:'relation_type',label:'新成员是所选成员的',options:['SPOUSE','PARENT','CHILD','SIBLING','OTHER']}, {name:'beneficiary',label:'将这位成员标记为受益人',options:['false','true']}],
  insurance: [{name:'policy_key',label:'保单唯一标识'}, {name:'protection_type',label:'保障类型'}, {name:'provider',label:'保险机构'}, {name:'coverage_amount',label:'保障金额',money:true}, {name:'annual_premium',label:'年度保费（未知可留空）',money:true,optional:true}, {name:'coverage_start',label:'保障开始日期',type:'date'}, {name:'coverage_end',label:'保障结束日期',type:'date',optional:true}],
}

function DeclarationForm({kind,onClose,onCreated}: {kind:OperationKind;onClose:()=>void;onCreated:()=>void}) {
  const refreshCurrent=useRefreshCurrent()
  const [cursor,setCursor]=useState(0)
  const people=useRemoteResource(()=>planningCommands.people(cursor),[cursor])
  const keyField={goal:'goal_key',budget:'budget_key',member:'code',insurance:'policy_key'}[kind]
  const [values,setValues]=useState<Record<string,string>>(()=>({[keyField]:declarationIdentity(kind),currency:'CNY',beneficiary:'false',
    source_reference:'用户在客户端手动登记',evidence_quality:'MANUAL_CONFIRMED',effective_at:localDateTime()}))
  const [preview,setPreview]=useState<Record<string,string|number|boolean|null>|null>(null)
  const [error,setError]=useState(''), [result,setResult]=useState('')
  const [busy,setBusy]=useState(false),[uncertain,setUncertain]=useState(false)
  const lock=useRef(false)
  const change=(name:string,value:string)=>{setValues(old=>({...old,[name]:value}));setError('')}
  const personField=kind==='member'?'related_person_id':kind==='insurance'?'insured_person_id':'person_id'
  const common:Field[]=[...(kind==='member'?[]:[{name:'currency',label:'币种'}]),{name:'source_reference',label:'补充说明 / 资料来源'}, {name:'evidence_quality',label:'资料确认情况',options:['MANUAL_CONFIRMED','ESTIMATED','REVIEW_REQUIRED']}, {name:'effective_at',label:'从什么时候开始记录',type:'datetime-local'}]
  const optionLabels:Record<string,string>={INCOME:'收入',EXPENSE:'支出',SPOUSE:'配偶',PARENT:'父母',CHILD:'子女',SIBLING:'兄弟姐妹',OTHER:'其他亲属 / 家人',false:'否',true:'是',MANUAL_CONFIRMED:'我已核对',ESTIMATED:'暂时估计',REVIEW_REQUIRED:'有待核实'}
  const visibleFields=[...fields[kind],...common].filter(f=>f.name!==keyField)
  function prepare(event:FormEvent) {
    event.preventDefault();setError('')
    const person=Number(values[personField])
    if (!Number.isSafeInteger(person)||!people.data?.items.some(item=>item.id===person)) {setError('请从当前家庭的正式成员列表选择，不得猜测成员 ID。');return}
    let effectiveAt:string
    try {effectiveAt=declarationTime(values.effective_at??'')} catch(e){setError((e as Error).message);return}
    const payload:Record<string,string|number|boolean|null>={scope:'personal',[personField]:person,recorded_at:new Date().toISOString()}
    for(const field of [...fields[kind],...common]) {
      const value=(values[field.name]??'').trim()
      if(!value&&!field.optional){setError(`请填写${field.label}。`);return}
      if(value&&field.money&&!decimalInput(value)){setError(`${field.label}必须是非负十进制文本，不允许科学计数法。`);return}
      if(field.name==='beneficiary')payload[field.name]=value==='true'
      else payload[field.name]=field.name==='effective_at'?effectiveAt:value||null
    }
    if(kind==='insurance')payload.beneficiary_person_id=null
    setPreview(payload)
  }
  async function confirm() {
    if(!preview||lock.current||uncertain)return
    lock.current=true;setBusy(true);setError('')
    try {
      const saved=await planningCommands.create(kind,preview)
      setResult(`已保存（${optionLabels[saved.evidence_quality]??saved.evidence_quality}）。如果正在查看过去的资料，请点“回到现在”查看新记录。登记不会改变账户余额。`)
      refreshCurrent();onCreated()
    } catch {
      setUncertain(true);setError('未获得成功确认。请关闭表单后刷新列表核查原唯一标识；本页不会自动重试，也不要换一个标识重复提交。')
    } finally {setBusy(false);lock.current=false}
  }
  return <section className="declaration-editor" aria-label={declarationLabels[kind]}>
    <header><h2>{declarationLabels[kind]}</h2><button type="button" disabled={busy} onClick={onClose}>关闭登记</button></header>
    <p>{kind==='member'?'选择一位已有成员，再填写新成员的称呼及两人的关系。':'填写你确认的资料，下一步会显示核对页面。'}登记不会改变账户余额。</p>
    {result?<p role="status" aria-label="登记结果">{result}</p>:preview?<div className="declaration-review">
      <h3>确认登记内容</h3><dl><div><dt>关联家庭成员</dt><dd>{people.data?.items.find(p=>p.id===preview[personField])?.display_name}</dd></div>{visibleFields.map(field=><div key={field.name}><dt>{field.label}</dt><dd>{preview[field.name]===null?'暂未填写':field.name==='effective_at'?new Date(String(preview[field.name])).toLocaleString():optionLabels[String(preview[field.name])]??String(preview[field.name])}</dd></div>)}</dl><details><summary>查看登记凭据</summary><p>编号：{String(preview[keyField])}</p><p>确认时间：{new Date(String(preview.recorded_at)).toLocaleString()}</p></details>
      <button type="button" disabled={busy||uncertain} onClick={()=>setPreview(null)}>返回修改</button><button type="button" disabled={busy||uncertain} onClick={confirm}>{busy?'正在登记…':'确认登记证据'}</button>
    </div>:<form onSubmit={prepare}>
      <label>关联家庭成员<select required value={values[personField]??''} disabled={!people.data||people.state==='ERROR'} onChange={e=>change(personField,e.target.value)}><option value="">请选择当前家庭成员</option>{people.data?.items.map(person=><option key={person.id} value={person.id}>{person.display_name}</option>)}</select></label>
      {people.error&&<p role="alert">无法读取正式成员列表，登记已禁用。</p>}
      <div className="selector-pagination"><button type="button" disabled={cursor===0} onClick={()=>{setCursor(0);change(personField,'')}}>首批成员</button><button type="button" disabled={people.data?.next_cursor==null} onClick={()=>{if(people.data?.next_cursor!=null){setCursor(people.data.next_cursor);change(personField,'')}}}>更多成员</button></div>
      {visibleFields.map(field=><div className="declaration-field" key={field.name}><label htmlFor={`${kind}-${field.name}`}>{field.label}</label>{field.options?<select id={`${kind}-${field.name}`} required value={values[field.name]??''} onChange={e=>change(field.name,e.target.value)}><option value="">请选择</option>{field.options.map(option=><option key={option} value={option}>{optionLabels[option]??option}</option>)}</select>:<input id={`${kind}-${field.name}`} required={!field.optional} type={field.type??'text'} step={field.type==='datetime-local'?'1':undefined} inputMode={field.money?'decimal':undefined} maxLength={256} value={values[field.name]??''} onChange={e=>change(field.name,e.target.value)}/>}</div>)}
      <button type="submit" disabled={!people.data||people.state==='ERROR'}>核对登记内容</button>
    </form>}
    {error&&<p role="alert">{error}</p>}
  </section>
}

export function PlanningDeclaration({kind,onCreated}: {kind:OperationKind;onCreated:()=>void}) {
  const [open,setOpen]=useState(false)
  return open?<DeclarationForm kind={kind} onClose={()=>setOpen(false)} onCreated={onCreated}/>:<button type="button" className="declaration-open" onClick={()=>setOpen(true)}>{declarationLabels[kind]}</button>
}
