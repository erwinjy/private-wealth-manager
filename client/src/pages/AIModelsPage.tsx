import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ai, modelStatus, tasks, type ModelCatalog, type Task, type AnalysisResult, type ModelConnection, type ConnectionCheck, type InferenceCheck } from '../api/ai'
import { useCutoff, CutoffControls } from '../context/CutoffContext'
import { ApiContractError } from '../api/client'
import { aiReason, aiPreflightRejected } from '../api/aiMessages'

export function SettingsPage() {
  return <section className="ai-settings"><h1>设置</h1><p>模型调用继续通过受控 AI Gateway；模型不能改写账务事实。</p><p><Link to="/settings/ai-models">AI Models · AI 模型</Link></p><h2>系统</h2><Link to="/settings/system/operations">运维与更新</Link></section>
}

export function AIModelsPage() {
  const [catalog,setCatalog]=useState<ModelCatalog | null>(null); const [error,setError]=useState(''); const [busy,setBusy]=useState(false)
  async function refresh(health=false) { setBusy(true); setError(''); try { setCatalog(await (health ? ai.health() : ai.models())) } catch(e) { setError(e instanceof Error ? e.message : '无法发现模型') } finally { setBusy(false) } }
  useEffect(()=>{void refresh()},[])
  async function configure(body: {action:string;key:string;task?:Task;keys?:string[]}) { if (!catalog) return; setBusy(true);setError('');try {setCatalog(await ai.configure(catalog,body))}catch(e){setError(e instanceof Error?e.message:'配置失败')}finally{setBusy(false)} }
  return <section className="ai-settings"><h1>AI Models · AI 模型</h1><p>发现范围：Gateway 运行主机的本地端点。NAS 与电脑的 localhost 不是同一台主机。发现不会自动启用、下载或加载模型。</p><div className="ai-toolbar"><button disabled={busy} onClick={()=>void refresh()}>Refresh · 刷新</button><button disabled={busy} onClick={()=>void refresh(true)}>Health Check · 健康检查</button><Link to="/ai/chat">打开对话</Link></div>{error && <p role="alert">{error}</p>}
    {catalog && <><p>健康检查验证模型目录可达，不代表模型已加载或推理成功；云端未实际调用时保持 UNVERIFIED。</p>{!catalog.can_configure && <p role="status">只读配置：需要显式配置模型管理员和现有 registry 文件。</p>}{catalog.default_invalid && <p role="alert">默认模型失效：请检查端点、可用模型和启用状态。不会自动选择其他模型。</p>}
      <ModelConnectionForm catalog={catalog} busy={busy} setBusy={setBusy} onSaved={setCatalog}/>
      <InferenceChecks catalog={catalog}/>
      <h2>Provider 列表</h2>{catalog.providers.map(p=><section className="ai-provider" key={p.id}><h3>{p.kind}</h3><code>{p.endpoint}</code><p>{p.status}{p.reason && ` · ${p.reason}`}</p><ul>{p.models.map(m=><li key={m.key}><span>{m.model}</span> <small>{m.enabled?'已启用':'未启用'}</small> <button disabled={busy || !catalog.can_configure} onClick={()=>void configure({action:m.enabled?'DISABLE':'ENABLE',key:m.key})}>{m.enabled?'Disable · 禁用':'Enable · 启用'}</button></li>)}</ul>{p.status === 'ONLINE' && p.models.length===0 && <p>模型列表为空</p>}</section>)}
      <h2>已配置 Model 列表</h2><ul>{catalog.configured_models.map(m=><li className="ai-configured" key={m.key}><span>{m.model} · {m.endpoint}</span><small>{modelStatus(catalog,m)} · {m.enabled?'已启用':'已禁用'}</small><button disabled={busy || !catalog.can_configure} onClick={()=>void configure({action:m.enabled?'DISABLE':'ENABLE',key:m.key})}>{m.enabled?'禁用':'启用'}</button><button disabled={busy || !m.enabled || !catalog.can_configure} onClick={()=>void configure({action:'SET_DEFAULT',key:m.key})}>{catalog.default_key===m.key?'默认模型':'Set Default · 设为默认'}</button></li>)}</ul>
      <h2>任务级路由</h2><p>每行第一项是主模型，后续项是可选回退。必须在对话中允许回退；云端仍需逐次明确授权。</p>{tasks.map(task=><TaskRoute key={task} task={task} catalog={catalog} busy={busy} save={configure}/>)}</>}
  </section>
}
function InferenceChecks({catalog}:{catalog:ModelCatalog}) {
  const [running,setRunning]=useState<string[]>([]),[results,setResults]=useState<Record<string,InferenceCheck>>({}),[errors,setErrors]=useState<Record<string,string>>({})
  const [consent,setConsent]=useState(false),[budget,setBudget]=useState('0'),[currency,setCurrency]=useState('USD')
  const [requests] = useState(()=>new Map<string,{id:string;body:{cloud_consent:boolean;budget:string;budget_currency:string}}>())
  async function test(key:string) {
    if(running.includes(key))return
    const original=requests.get(key)??{id:crypto.randomUUID(),body:{cloud_consent:consent,budget,budget_currency:currency}}
    requests.set(key,original);setRunning(old=>[...old,key]);setErrors(old=>({...old,[key]:''}))
    try {const result=await ai.testInference(key,original.body,original.id);setResults(old=>({...old,[key]:result}));requests.delete(key)}
    catch(e){const rejected=e instanceof ApiContractError&&[401,403,422].includes(e.status);if(rejected)requests.delete(key);setErrors(old=>({...old,[key]:`${e instanceof Error?e.message:'测试失败'}。${rejected?'请求未通过检查，请修正后再测试。':'再次点击会核查同一次测试，避免重复计费。'}`}))}
    finally{setRunning(old=>old.filter(v=>v!==key))}
  }
  return <section className="ai-connection"><h2>实际回答测试</h2><p>保存并启用模型后，发送一条固定测试消息，验证模型能完成回答。不会读取或发送你的财务资料。不同模型可以同时测试，结果分别显示。</p>
    <label className="ai-check"><input type="checkbox" checked={consent} onChange={e=>setConsent(e.target.checked)}/>允许本次外部 API 测试（可能按接口价格收费）</label>
    <label>每个模型的测试费用上限<input aria-label="测试费用上限" inputMode="decimal" pattern="[0-9]+(\.[0-9]+)?" value={budget} onChange={e=>setBudget(e.target.value)}/></label><label>测试预算币种<input aria-label="测试预算币种" pattern="[A-Z]{3}" value={currency} onChange={e=>setCurrency(e.target.value)}/></label>
    {catalog.configured_models.map(model=><div className="ai-configured" key={model.key}><b>{model.model} · {model.cloud?'外部 API':'本地模型'}</b><button disabled={!catalog.can_configure||!model.enabled||running.includes(model.key)||Boolean(model.cloud&&!consent)} onClick={()=>void test(model.key)}>{running.includes(model.key)?'正在等待实际回答…':`测试回答：${model.model}`}</button>
      {results[model.key]&&!running.includes(model.key)&&<div role="status"><p>{results[model.key].inference_verified?'已验证：模型完成实际回答':'尚未通过实际回答测试'}</p><p>{results[model.key].analysis??aiReason(results[model.key].reason)}</p>{results[model.key].usage&&<small>实际用量：输入 {results[model.key].usage!.input_units}，输出 {results[model.key].usage!.output_units}；{results[model.key].cost==null?'费用未知':`按配置价格估算费用 ${results[model.key].cost} ${results[model.key].cost_currency??''}，实际扣费以服务商为准`}</small>}{model.cloud&&!results[model.key].inference_verified&&!aiPreflightRejected(results[model.key].reason)&&<p>外部接口可能已经受理，费用暂不能确定。请核对服务商记录后再主动发起新测试。</p>}</div>}{errors[model.key]&&<p role="alert">{errors[model.key]}</p>}</div>)}
  </section>
}
function ModelConnectionForm({catalog,busy,setBusy,onSaved}:{catalog:ModelCatalog;busy:boolean;setBusy:(v:boolean)=>void;onSaved:(c:ModelCatalog)=>void}) {
  const [kind,setKind]=useState('ollama');const [endpoint,setEndpoint]=useState('');const [model,setModel]=useState('');const [apiKey,setApiKey]=useState('')
  const [enabled,setEnabled]=useState(false);const [cloudAllowed,setCloudAllowed]=useState(false);const [version,setVersion]=useState('');const [effective,setEffective]=useState('');const [currency,setCurrency]=useState('USD');const [inputPrice,setInputPrice]=useState('');const [outputPrice,setOutputPrice]=useState('')
  const [check,setCheck]=useState<ConnectionCheck|null>(null);const [error,setError]=useState('');const [saved,setSaved]=useState(false)
  const [editing,setEditing]=useState('');const [timeout,setTimeoutValue]=useState(30);const [outputLimit,setOutputLimit]=useState(512);const [contextBytes,setContextBytes]=useState(16000)
  const cloud=kind==='openai'||kind==='compatible'
  function invalidate(){setCheck(null);setError('');setSaved(false)}
  function edit(key:string) {
    const item=catalog.configured_models.find(m=>m.key===key),settings=item?.connection
    setEditing(key);setApiKey('');invalidate()
    if(!item||!settings){setKind('ollama');setEndpoint('');setModel('');setEnabled(false);setCloudAllowed(false);setVersion('');setEffective('');setCurrency('USD');setInputPrice('');setOutputPrice('');setTimeoutValue(30);setOutputLimit(512);setContextBytes(16000);return}
    setKind(item.provider==='local'?(item.local_protocol==='ollama'?'ollama':'local-compatible'):item.provider??'compatible')
    setEndpoint(item.endpoint);setModel(item.model);setEnabled(item.enabled);setCloudAllowed(settings.cloud_allowed)
    setVersion(settings.rate_card?.version??'');setEffective(settings.rate_card?.effective_at??'');setCurrency(settings.rate_card?.currency??'USD');setInputPrice(settings.rate_card?.input_per_million??'');setOutputPrice(settings.rate_card?.output_per_million??'')
    setTimeoutValue(settings.timeout_seconds);setOutputLimit(settings.output_limit);setContextBytes(settings.context_bytes)
  }
  function body(probe=false):ModelConnection {
    return {provider:cloud?kind as 'openai'|'compatible':'local',endpoint,model:model||(probe?'directory-probe':''),local_protocol:kind==='ollama'?'ollama':'openai-compatible',
      ...(apiKey?{api_key:apiKey}:{}),enabled:probe?false:enabled,cloud_allowed:cloud&&cloudAllowed,
      output_limit:outputLimit,context_bytes:contextBytes,timeout_seconds:timeout,
      ...(!probe&&cloud&&(inputPrice||outputPrice||version||effective)?{rate_card:{version,effective_at:effective,currency,input_per_million:inputPrice,output_per_million:outputPrice}}:{})}
  }
  async function probe(){setBusy(true);invalidate();try{setCheck(await ai.checkConnection(body(true)))}catch(e){setError(e instanceof Error?e.message:'连接检查失败')}finally{setBusy(false)}}
  async function save(e:React.FormEvent){e.preventDefault();setBusy(true);setError('');setSaved(false);try{onSaved(await ai.saveConnection(catalog,body()));setApiKey('');setSaved(true);setCheck(null)}catch(e){setError(e instanceof Error?e.message:'连接保存失败')}finally{setBusy(false)}}
  return <section className="ai-connection"><h2>添加本地模型 / 外部 API</h2><p>同一接口可添加多个模型。保存后在上方对话入口切换模型；所有调用仍经过 AI Gateway。</p>
    <label>新建或编辑连接<select aria-label="新建或编辑连接" disabled={busy||!catalog.can_configure} value={editing} onChange={e=>edit(e.target.value)}><option value="">新建连接</option>{catalog.configured_models.filter(m=>m.connection).map(m=><option key={m.key} value={m.key}>{m.model} · {m.endpoint}</option>)}</select></label>
    {editing&&<p>正在编辑已保存连接。密钥留空会保留原密钥；更换地址或模型请先选择“新建连接”。</p>}
    <form onSubmit={e=>void save(e)} autoComplete="off"><fieldset disabled={busy||!catalog.can_configure}><legend>模型连接</legend><div className="ai-connection-grid">
      <label>接口类型<select aria-label="接口类型" disabled={Boolean(editing)} value={kind} onChange={e=>{setKind(e.target.value);setApiKey('');setCloudAllowed(false);setEnabled(false);invalidate()}}><option value="ollama">Ollama · 本地 / 已授权电脑中继</option><option value="local-compatible">LM Studio / 本地兼容接口</option><option value="openai">OpenAI 官方 API</option><option value="compatible">外部 OpenAI-compatible API</option></select></label>
      <label>接口地址<input aria-label="接口地址" readOnly={Boolean(editing)} type="url" required maxLength={512} placeholder={cloud?'https://api.example.com/v1':'http://127.0.0.1:11434'} value={endpoint} onChange={e=>{setEndpoint(e.target.value);setApiKey('');invalidate()}}/></label>
      <label>模型名称<input aria-label="模型名称" readOnly={Boolean(editing)} required maxLength={128} value={model} onChange={e=>{setModel(e.target.value);invalidate()}} placeholder="填写精确模型 ID，或先获取模型列表"/></label>
      {cloud&&<label>API 密钥<input aria-label="API 密钥" type="password" autoComplete="new-password" spellCheck={false} maxLength={4096} value={apiKey} onChange={e=>{setApiKey(e.target.value);invalidate()}} placeholder="仅写入受保护存储；已有同一模型可留空保留"/></label>}
    </div>
    {!cloud&&<p>NAS 的 127.0.0.1 指 NAS 服务自身；电脑模型须通过已授权的局域网中继连接，不会扫描局域网或自动加载模型。</p>}
    <button type="button" disabled={!endpoint||(cloud&&!model)} onClick={()=>void probe()}>获取模型列表 / 检查地址</button>
    {check&&<div className="ai-connection-result" role="status"><p>{check.status} · {check.reason??'模型目录检查'}。仅验证目录，不代表推理成功。</p>{model&&<p>所选模型：{check.models.includes(model)?'目录中可用':'目录中未确认'}</p>}{check.models.length>0&&<label>可用模型<select aria-label="可用模型" disabled={Boolean(editing)} value={check.models.includes(model)?model:''} onChange={e=>{setModel(e.target.value);setSaved(false)}}><option value="">请选择模型</option>{check.models.map(name=><option key={name} value={name}>{name}</option>)}</select></label>}</div>}
    <label className="ai-check"><input type="checkbox" checked={enabled} onChange={e=>setEnabled(e.target.checked)}/>保存后启用此模型</label>
    {cloud&&<><label className="ai-check"><input type="checkbox" checked={cloudAllowed} onChange={e=>setCloudAllowed(e.target.checked)}/>允许此接口用于云端调用（每次对话仍需授权）</label><details open={enabled}><summary>云端费用与预算保护</summary><p>启用云端必须填写真实价格；未知价格不会被当作免费。</p><div className="ai-connection-grid">
      <label>价格版本<input required={enabled} maxLength={64} value={version} onChange={e=>setVersion(e.target.value)}/></label><label>价格生效时间（含时区）<input required={enabled} value={effective} placeholder="例如 2026-11-07T00:00:00+08:00" onChange={e=>setEffective(e.target.value)}/></label>
      <label>价格币种<input required={enabled} pattern="[A-Z]{3}" value={currency} onChange={e=>setCurrency(e.target.value)}/></label><label>每百万输入单位价格<input required={enabled} inputMode="decimal" pattern="[0-9]+(\.[0-9]+)?" value={inputPrice} onChange={e=>setInputPrice(e.target.value)}/></label><label>每百万输出单位价格<input required={enabled} inputMode="decimal" pattern="[0-9]+(\.[0-9]+)?" value={outputPrice} onChange={e=>setOutputPrice(e.target.value)}/></label>
    </div><p>费用按这里的价格估算。服务商可能有缓存优惠或分时价格，实际扣费以服务商账单为准。</p></details></>}
    <details><summary>高级设置</summary><p>较大的本地模型首次加载可能需要更久。等待时间最长60秒；回答长度不足时可以调整，但云端费用上限仍会检查。</p><div className="ai-connection-grid">
      <label>等待时间（秒）<input aria-label="等待时间（秒）" type="number" min={1} max={60} required value={timeout} onChange={e=>{setTimeoutValue(Number(e.target.value));invalidate()}}/></label>
      <label>回答长度上限<input aria-label="回答长度上限" type="number" min={32} max={4096} required value={outputLimit} onChange={e=>{setOutputLimit(Number(e.target.value));invalidate()}}/></label>
      <label>内容长度上限（字节）<input aria-label="内容长度上限（字节）" type="number" min={256} max={64000} required value={contextBytes} onChange={e=>{setContextBytes(Number(e.target.value));invalidate()}}/></label>
    </div></details>
    <button type="submit">保存模型连接</button></fieldset></form>{error&&<p role="alert">{error}</p>}{saved&&<p role="status">模型连接已保存。密钥不会回显；可在模型列表设为默认或配置任务路由。</p>}
  </section>
}
function TaskRoute({task,catalog,busy,save}:{task:Task;catalog:ModelCatalog;busy:boolean;save:(body:{action:string;key:string;task?:Task;keys?:string[]})=>Promise<void>}) {
  const [keys,setKeys]=useState<string[]>(catalog.task_routes[task] ?? [''])
  useEffect(()=>setKeys(catalog.task_routes[task] ?? ['']),[catalog,task])
  return <div className="ai-route"><label>{task}</label>{[0,1,2].map(i=><select disabled={busy || !catalog.can_configure} aria-label={`${task} 模型 ${i+1}`} key={i} value={keys[i] ?? ''} onChange={e=>setKeys(old=>{const next=[...old];next[i]=e.target.value;return next})}><option value="">{i===0?'未映射':'不回退'}</option>{catalog.configured_models.filter(m=>m.enabled).map(m=><option key={m.key} value={m.key}>{m.model} · {m.endpoint}</option>)}</select>)}<button disabled={busy || !catalog.can_configure || !keys[0]} onClick={()=>{const route=keys.filter(Boolean);void save({action:'TASK_ROUTE',key:route[0],task,keys:route})}}>保存 {task}</button></div>
}

export function AIChatPage() {
  const [catalog,setCatalog]=useState<ModelCatalog|null>(null);const [selected,setSelected]=useState('');const [task,setTask]=useState<Task>('chat');const [question,setQuestion]=useState('');const [error,setError]=useState('');const [result,setResult]=useState<AnalysisResult|null>(null);const [busy,setBusy]=useState(false);const [fallback,setFallback]=useState(false);const [consent,setConsent]=useState(false);const [budget,setBudget]=useState('0');const [currency,setCurrency]=useState('USD')
  const {economicAsOf,knowledgeAsOf}=useCutoff()
  useEffect(()=>{ai.models().then(setCatalog).catch(e=>setError(e.message))},[])
  const selectedModel=catalog?.configured_models.find(m=>m.key===selected)
  const pending=useRef<{key:string;body:Record<string,unknown>}|null>(null)
  const sending=useRef(false)
  const [uncertain,setUncertain]=useState(false)
  async function submit(e:React.FormEvent) {
    e.preventDefault();if(sending.current)return
    sending.current=true;setBusy(true);setError('');setResult(null)
    const attempt=pending.current??{key:crypto.randomUUID(),body:{scope:'personal',task,selected_model_key:selected||null,allow_fallback:fallback,question,economic_as_of:economicAsOf,knowledge_as_of:knowledgeAsOf||null,requested_at:new Date().toISOString(),cloud_consent:consent,budget,budget_currency:currency,currency:'CNY'}}
    pending.current=attempt
    try{setResult(await ai.analyze(attempt.body,attempt.key));pending.current=null;setUncertain(false)}
    catch(err){
      if(err instanceof ApiContractError&&[401,403,422].includes(err.status)){pending.current=null;setUncertain(false)}
      else setUncertain(true)
      setError(err instanceof Error?err.message:'调用失败')
    }finally{setBusy(false);sending.current=false}
  }
  return <section className="ai-settings"><h1>财富助手 · 受控对话</h1><div className="ai-toolbar"><label>当前模型<select disabled={busy||uncertain} aria-label="当前模型" value={selected} onChange={e=>{setSelected(e.target.value);setResult(null);setError('')}}><option value="">任务映射 / 默认模型</option>{catalog?.configured_models.filter(m=>m.enabled).map(m=><option key={m.key} value={m.key}>{m.model} · {m.endpoint} · {modelStatus(catalog!,m)}</option>)}</select></label><label>任务<select disabled={busy||uncertain} aria-label="任务" value={task} onChange={e=>setTask(e.target.value as Task)}>{tasks.map(t=><option key={t}>{t}</option>)}</select></label><Link to="/settings/ai-models">管理模型</Link></div><p>AI 输出仅为分析，不是 Financial Truth；research 不表示提供实时联网资料，structured_output 仍受现有安全 JSON 输出合同约束。</p>{selectedModel && <p role="status">{modelStatus(catalog!,selectedModel)}</p>}{catalog?.default_invalid && !selected && <p role="alert">默认模型失效，请手动选择已启用模型或修复任务映射。</p>}<CutoffControls/>
    <form onSubmit={e=>void submit(e)}><fieldset disabled={busy||uncertain}><label>问题<textarea aria-label="问题" required maxLength={12000} value={question} onChange={e=>setQuestion(e.target.value)}/></label><label><input type="checkbox" checked={fallback} onChange={e=>setFallback(e.target.checked)}/>允许使用已配置的任务回退</label><label><input type="checkbox" checked={consent} onChange={e=>setConsent(e.target.checked)}/>本次允许云端调用（只发送现有匿名化聚合上下文，不发送任意原文问题）</label><label>费用上限<input aria-label="费用上限" value={budget} onChange={e=>setBudget(e.target.value)} pattern="[0-9]+(\.[0-9]+)?" required /></label><label>预算币种<input aria-label="预算币种" value={currency} onChange={e=>setCurrency(e.target.value)} pattern="[A-Z]{3}" required /></label></fieldset>{uncertain&&<p role="status">上次请求的结果尚未确认。重试会核对同一请求，避免重复调用和计费；本次问题、模型和预算保持原值。</p>}<button disabled={busy || !catalog}>{uncertain?'核对并重试上次请求':'发送'}</button></form>{error && <p role="alert">{error}</p>}{result && <article aria-live="polite"><h2>{result.status}</h2><p className="ai-output">{result.analysis ?? result.reason ?? '模型不可用'}</p><small>Financial Truth writes = {result.financial_writes} · Model = {result.model_key ?? '未成功调用'}</small>{result.attempts?.map(a=><p key={a.key}>{a.key}: {a.state}</p>)}</article>}</section>
}
