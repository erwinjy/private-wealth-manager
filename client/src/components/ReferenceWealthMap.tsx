import { Building2, Camera, Car, Coins, Gem, GraduationCap, Landmark, PiggyBank, ShieldCheck, TrendingUp, Umbrella, Users, UserRound, ArrowUpRight } from 'lucide-react'
import { Link } from 'react-router-dom'
import type { CSSProperties } from 'react'
import type { FamilyWealthData, WealthComponent } from '../api/types'
import type { Member } from '../api/modules'
import { formatMoney } from '../utils/money'
import panoramaArtwork from '../assets/family-wealth-map-v2.png'

export type CoreWealthKey = 'cash' | 'equities' | 'bonds' | 'gold' | 'real_estate' | 'retirement' | 'provident_fund'
export type WealthKey = CoreWealthKey | 'insurance' | 'education' | 'vehicle' | 'camera_gear'
export const wealthNodes: Array<{ key: WealthKey; label: string; legacy?: string; icon: typeof Landmark; zone: string; theme: string; x: number; y: number; route: string; semantics: string; core: boolean }> = [
  { key: 'cash', label: '现金与短期资金', legacy: '现金与活钱', icon: Landmark, zone: 'safety', theme: 'lake', x: 21.5, y: 40.5, route: '/accounts', semantics: '金额采用服务现金类资产口径；不会将短债或目标资金自行并入。', core: true },
  { key: 'insurance', label: '保险保障', icon: ShieldCheck, zone: 'safety', theme: 'jade', x: 13.3, y: 55.6, route: '/protection/insurance', semantics: '保障额度不是净资产；查看已声明保单和证据。', core: false },
  { key: 'provident_fund', label: '公积金', icon: Coins, zone: 'safety', theme: 'aqua', x: 26.3, y: 70.6, route: '/accounts', semantics: '只展示服务提供的公积金组件，缺失时不补造。', core: true },
  { key: 'education', label: '教育金', icon: GraduationCap, zone: 'life', theme: 'gold', x: 48.4, y: 37.6, route: '/planning/goals', semantics: '教育目标金额不是已有资产，也不会由浏览器计算完成率。', core: false },
  { key: 'real_estate', label: '住房安居', legacy: '不动产', icon: Building2, zone: 'life', theme: 'rose', x: 40.7, y: 49.5, route: '/real-assets', semantics: '估值、质量与时间来自服务；不复用截图中的房产金额。', core: true },
  { key: 'retirement', label: '退休生活', legacy: '养老储备', icon: Umbrella, zone: 'life', theme: 'violet', x: 59.8, y: 51.5, route: '/planning/goals', semantics: '已有退休资产组件与规划目标分开，不以目标金额代替资产。', core: true },
  { key: 'vehicle', label: '车辆', icon: Car, zone: 'life', theme: 'rose', x: 50.3, y: 65.5, route: '/real-assets', semantics: '进入现有实物资产服务查看车辆记录；列表金额不在前端合计。', core: false },
  { key: 'equities', label: '权益基金 / 股票', legacy: '权益投资', icon: TrendingUp, zone: 'growth', theme: 'sun', x: 77.5, y: 42.5, route: '/portfolio/equity_portfolio', semantics: '首页金额为服务权益资产组件；基金细分和穿透使用正式详情，不将权益总额冒充仅基金。', core: true },
  { key: 'bonds', label: '债券投资', legacy: '稳健资产', icon: PiggyBank, zone: 'growth', theme: 'jade', x: 92, y: 51.7, route: '/portfolio/bond_portfolio', semantics: '金额与分类来自服务债券组件，不按产品名称猜测。', core: true },
  { key: 'gold', label: '黄金配置', legacy: '黄金', icon: Gem, zone: 'growth', theme: 'gold', x: 80.1, y: 60.5, route: '/portfolio/gold', semantics: '黄金金额、证据和估计状态直接来自服务。', core: true },
  { key: 'camera_gear', label: '摄影器材', icon: Camera, zone: 'growth', theme: 'aqua', x: 72.3, y: 70.5, route: '/real-assets', semantics: '查看已有器材资产和估值证据；不假称外部二手行情已接通。', core: false },
]
const zones = [
  { id: 'safety', title: '安全底座', subtitle: '守住当下，抵御风险' },
  { id: 'life', title: '生活与责任', subtitle: '平稳现在，照顾家人' },
  { id: 'growth', title: '增长与传承', subtitle: '积累未来，传承价值' },
]

// Four additional navigation entries have no financial amount model; never aggregate lists.
export function componentFor(data: FamilyWealthData, key: WealthKey): WealthComponent {
  return wealthNodes.find(node => node.key === key)!.core ? data[key as CoreWealthKey] : { value: null, status: 'UNKNOWN', quality: 'UNKNOWN', provenance: [] }
}

// Preserve the existing null amount marker and make its UNKNOWN meaning explicit.
function displayAmount(component: WealthComponent) { return component.value === null ? '— · UNKNOWN' : formatMoney(component.value) }

function FamilyHorizon({ members, state }: { members?: Member[]; state: 'UNKNOWN' | 'READY' | 'ERROR' }) {
  const roles = [{ label: '本人', types: ['SELF'] }, { label: '配偶', types: ['SPOUSE'] }, { label: '父母', types: ['PARENT', 'FATHER', 'MOTHER'] }]
  return <div className="family-horizon" aria-label="家庭关系信息">
    <a className="family-person" href="/family"><span className="family-portrait"><Users/></span><b>家庭</b><small>当前家庭范围</small></a>
    {roles.map(role => {
      const entries = (members ?? []).filter(member => role.types.includes(member.relation_type))
      return <a key={role.label} className="family-person" href="/family"><span className="family-portrait"><UserRound/></span><b>{role.label}</b><small>{state !== 'READY' ? '资料未读取 · UNKNOWN' : entries.length === 0 ? '未声明 · UNKNOWN' : entries.length === 1 ? entries[0].display_name : '多条声明 · 查看家庭'}</small></a>
    })}<span className="family-connection" aria-hidden="true"/>
  </div>
}

export function WealthMap({ data, selected, onSelect, members, membersState = 'UNKNOWN' }: { data: FamilyWealthData; selected: WealthKey; onSelect: (key: WealthKey) => void; members?: Member[]; membersState?: 'UNKNOWN' | 'READY' | 'ERROR' }) {
  const expanded = (members ?? []).some(member => member.display_name.length > 30) || wealthNodes.some(node => { const c = componentFor(data, node.key); return displayAmount(c).length > 18 || c.status.length > 24 })
  return <section className={`wealth-map reference-map${expanded ? ' expanded-readability' : ''}`} aria-label="家庭财富地图">
    <img className="panorama-landscape" src={panoramaArtwork} alt="" aria-hidden="true"/><FamilyHorizon members={members} state={membersState}/>
    <div className="wealth-zones">{zones.map(zone => <section key={zone.id} className={`wealth-zone zone-${zone.id}`} aria-label={zone.title}>
      <header><h2>{zone.title}</h2><p>{zone.subtitle}</p></header><div className="zone-islands">{wealthNodes.filter(node => node.zone === zone.id).map(({ key, label, legacy, icon: Icon, theme, x, y, core }) => {
        const component = componentFor(data, key)
        return <button key={key} data-wealth-key={key} data-node-kind={core ? 'CORE_COMPONENT' : 'DETAIL_ENTRY'} className={`wealth-hotspot ${core ? 'map-node' : 'reference-detail-node'} ${theme}${selected === key ? ' selected' : ''}`} style={{ '--node-x': `${x}%`, '--node-y': `${y}%` } as CSSProperties} onClick={() => onSelect(key)} aria-pressed={selected === key} aria-controls="wealth-selection-detail" aria-label={`${label}${legacy ? `（${legacy}）` : ''}，${displayAmount(component)}，${component.status}`}>
          <span className="node-icon"><Icon/></span><span className="node-copy"><b>{label}</b><small>{displayAmount(component)}</small><em>{component.status.replaceAll('_', ' ')}</em></span>
        </button>
      })}</div>
    </section>)}</div><p className="map-caption">点击石台查看详情 · 金额与质量直接来自服务器 · 未知信息不补造</p>
  </section>
}

export function WealthDetail({ data, selected }: { data: FamilyWealthData; selected: WealthKey }) {
  const def = wealthNodes.find(node => node.key === selected)!
  const component = componentFor(data, selected)
  const Icon = def.icon
  return <section id="wealth-selection-detail" className="wealth-detail reference-detail" aria-live="polite" aria-label="选中财富详情">
    <div className="selected-wealth"><span className={`detail-symbol ${def.theme}`}><Icon/></span><div><span className="eyebrow">当前选择</span><h2>{def.label}</h2><p>{def.semantics}</p></div></div>
    <div className="selected-evidence"><span>当前记录</span><p className="detail-amount">{displayAmount(component)}</p><dl><div><dt>数据状态</dt><dd>{component.status.replaceAll('_', ' ')}</dd></div><div><dt>证据质量</dt><dd>{component.quality.replaceAll('_', ' ')}</dd></div><div><dt>经济截至</dt><dd>{data.as_of}</dd></div><div><dt>来源模块</dt><dd>{component.provenance.map(item => item.module_id).join('、') || '暂无正式金额来源'}</dd></div></dl></div>
    <div className="wealth-detail-actions"><Link className="primary-action" to={def.route}>查看详情 <ArrowUpRight/></Link><Link className="text-link" to="/accounts">浏览资金来源 <ArrowUpRight/></Link><Link className="text-link" to="/attention">查看待核对项目 <ArrowUpRight/></Link></div>
    <div className="selection-planning-fields"><span>目标金额：UNKNOWN</span><span>已达成比例：UNKNOWN</span><span>目标时间：UNKNOWN</span><span>关联账户：UNKNOWN</span><small>这些字段未由此读模型提供，不能由当前页面推算；在对应正式详情中查看。</small></div>
    {component.value === null && <div className="unavailable-note"><b>此金额组件未提供正式数值</b><p>{component.status === 'UNAVAILABLE' ? '没有正式数据能力，因此不显示推测值。' : '缺失金额保持 UNKNOWN，不显示推测值。'}</p><small>这里指当前金额读模型，不代表相关服务或家庭资产不存在。未配置入口不会被表示为零资产。</small></div>}
  </section>
}
