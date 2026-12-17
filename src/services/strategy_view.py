"""Truthful legacy account snapshot view; no inferred product evidence."""
from decimal import Decimal as D
from src.longterm.versions import RevisionStore
from src.longterm.strategy_blueprint import TOP_LEVEL_LABELS
from src.longterm.strategic_bucket_resolver import aggregate
from src.services.ledger import current_holdings,latest_snapshot
from src.models.entities import Instrument
from src.services.strategic_evidence import StrategicEvidenceStore


def strategy_summary(db, account_id, day):
    active=RevisionStore(db).active('IPS')
    targets=active['payload']['target_allocation'] if active else {}
    if set(targets)!=set(TOP_LEVEL_LABELS):
        return '存在新版推荐核心策略 40 / 35 / 15 / 10，可选择修订；当前 IPS 保持不变。'
    positions=[];as_of=day+'T23:59:59+08:00';evidence=StrategicEvidenceStore(db)
    with db.session() as s:
        holdings,complete=current_holdings(s,account_id,day) if account_id else ({},False)
        for iid,(holding,observed) in holdings.items():
            product=s.get(Instrument,iid)
            positions.append(dict(symbol=str(iid),name=product.name,value=holding.market_value if observed==day else None,
                metadata=evidence.at(product.code or str(iid),as_of)))
        snapshot=latest_snapshot(s,account_id,day) if account_id else None
        cash_metadata=dict(verified=True,source=f'ACCOUNT_SNAPSHOT:{snapshot.id}',available_at=day+'T00:00:00+08:00',
            valid_until=as_of,vehicle='CASH',exposure_leaf='MONEY_ULTRASHORT_CASH') if snapshot and snapshot.captured_at==day else {}
        positions.append(dict(symbol='ACCOUNT_CASH',value=snapshot.cash if snapshot and snapshot.captured_at==day else None,metadata=cash_metadata))
    report=aggregate(positions,as_of)
    lines=['当前账户（不代表全家长期资产） · 已确认目标 / 已分类实际 / 偏离（百分点）：']
    for k,label in TOP_LEVEL_LABELS.items():
        target=D(targets[k]);actual=report['allocation'][k]
        lines.append(f'{label}：{target:.2%} / {actual:.2%} / {(actual-target)*100:+.2f}')
    lines.append(f'战略覆盖率 {report["coverage"]:.2%} · 账户清单'+('完整' if complete else '未确认完整'))
    lines.append('confidence / lookthrough_status：'+', '.join(sorted({r['confidence']+'/'+r['lookthrough_status'] for r in report['rows']})))
    if report['missing_values']:lines.append('存在缺失或过期金额：实际比例和偏离暂不可用于交易。')
    lines.append('UNCLASSIFIED 资产不计入已分类实际；旧持仓缺少已核验战略资料，需复核后才能生成方案。')
    return '\n'.join(lines)
