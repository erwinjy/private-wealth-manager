import { createContext, useContext, useCallback, useMemo, useState } from 'react'

interface CutoffValue { economicAsOf: string; knowledgeAsOf: string; setEconomicAsOf: (value: string) => void; setKnowledgeAsOf: (value: string) => void; returnToPresent:()=>void; refreshCurrent:()=>void }
const CutoffContext = createContext<CutoffValue | null>(null)

export function CutoffProvider({ children }: { children: React.ReactNode }) {
  const [economicAsOf, updateEconomicAsOf] = useState(() => new Date().toISOString())
  const [present,setPresent]=useState(true)
  const [knowledgeAsOf, setKnowledgeAsOf] = useState('')
  const setEconomicAsOf=useCallback((value:string)=>{setPresent(false);updateEconomicAsOf(value)},[])
  const returnToPresent=useCallback(()=>{setPresent(true);updateEconomicAsOf(new Date().toISOString());setKnowledgeAsOf('')},[])
  const refreshCurrent=useCallback(()=>{if(present)updateEconomicAsOf(new Date().toISOString())},[present])
  const value = useMemo(() => ({ economicAsOf, knowledgeAsOf, setEconomicAsOf, setKnowledgeAsOf, returnToPresent,refreshCurrent }), [economicAsOf, knowledgeAsOf,setEconomicAsOf,returnToPresent,refreshCurrent])
  return <CutoffContext.Provider value={value}>{children}</CutoffContext.Provider>
}
export function useCutoff() { const value = useContext(CutoffContext); if (!value) throw new Error('CutoffProvider missing'); return value }
export function useRefreshCurrent() { return useContext(CutoffContext)?.refreshCurrent??(()=>{}) }

export function CutoffControls() {
  const { economicAsOf, knowledgeAsOf, setEconomicAsOf, setKnowledgeAsOf,returnToPresent } = useCutoff()
  return <div className="cutoff-controls"><label>查看截至<input aria-label="经济截止时间" value={economicAsOf} onChange={(e) => setEconomicAsOf(e.target.value)} /></label><button type="button" onClick={returnToPresent}>回到现在</button><label>仅使用当时已知资料（可选）<input aria-label="认知截止时间" value={knowledgeAsOf} onChange={(e) => setKnowledgeAsOf(e.target.value)} placeholder="留空＝使用目前已确认的资料" /></label></div>
}
