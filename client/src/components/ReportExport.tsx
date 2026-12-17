export function reportExportUrl(economic:string,knowledge:string,format:'json'|'csv'){
  const query=new URLSearchParams({economic_as_of:economic,format})
  if(knowledge)query.set('knowledge_as_of',knowledge)
  return `${import.meta.env.VITE_API_BASE??'/api'}/client/reports/household/download?${query}`
}
export function ReportExport({economic,knowledge}:{economic:string;knowledge:string}){
  return <section aria-label="报告导出"><h2>下载报告</h2><p>导出服务器的同一份有界报告，包含时间范围、证据质量、缺失项及分页信息；不是完整交易流水，不在浏览器重新计算金额。</p><div className="editorial-links"><a href={reportExportUrl(economic,knowledge,'json')} download="pwos-household-report.json">下载 JSON 报告</a><a href={reportExportUrl(economic,knowledge,'csv')} download="pwos-household-report.csv">下载 CSV 报告</a></div></section>
}
