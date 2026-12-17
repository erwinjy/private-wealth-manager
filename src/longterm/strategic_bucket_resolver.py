"""Evidence-only product to strategy mapping. Names are never classification proof."""
from decimal import Decimal as D
from .formulas import nonnegative
from .strategy_blueprint import recommended_blueprint, TOP_LEVEL_LABELS
from src.providers.contracts import utc
from datetime import datetime, timezone

PARENTS={leaf:group for group, leaves in recommended_blueprint()['sub_allocation'].items() for leaf in leaves}
THEMES=('半导体','机器人','科创','人工智能','黄金矿业','semiconductor','robotics','mining','主题')


def _evidence_not_future(value, as_of):
    try:
        text=str(value)
        if len(text)==10:
            evidence=datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
        else:
            evidence=utc(text)
        return evidence <= utc(as_of)
    except (ValueError,TypeError):
        return False


def resolve(category='', subtype='', name='', metadata=None, as_of=None):
    m=metadata or {}
    theme=m.get('theme') or next((t for t in THEMES if t in str(name).lower()), None)
    result=dict(bucket='UNCLASSIFIED',leaf='UNCLASSIFIED',confidence='UNKNOWN',
                lookthrough_status='REVIEW_REQUIRED',theme=theme,source=m.get('source'))
    if m.get('verified') is not True or not m.get('source') or not as_of:
        return result
    try:
        if not utc(m['available_at']) <= utc(as_of) <= utc(m['valid_until']):return result
    except (ValueError,KeyError,TypeError):return result
    leaf=m.get('exposure_leaf')
    if leaf not in PARENTS or theme:return result
    if m.get('exposure_kind') in {'MINING_EQUITY','CONVERTIBLE','MIXED','LOW_GRADE_CREDIT'}:return result
    if m.get('holdings') is not None:
        # Only verified, complete, single-leaf look-through can classify the whole asset.
        holdings=m['holdings']
        try:
            if not holdings or sum(nonnegative(h['weight']) for h in holdings)!=1:return result
            if any(resolve(metadata=h['metadata'],as_of=as_of)['leaf']!=leaf for h in holdings):return result
        except (KeyError,ValueError,TypeError):return result
    if PARENTS[leaf]=='GLOBAL_EQUITY':
        if m.get('broad_market') is not True:return result
        region={'A_SHARE_BROAD':'CN_A','HK_CHINA_VALUE':'HK_CHINA','US_BROAD_QDII':'US',
                'OTHER_DEVELOPED_QDII':'DEVELOPED_EX_US_CN','OTHER_EMERGING_QDII':'EMERGING_EX_CN'}[leaf]
        if m.get('region')!=region or not m.get('benchmark'):return result
        if leaf.endswith('QDII') and m.get('vehicle')!='QDII':return result
    if PARENTS[leaf]=='CNY_HIGH_QUALITY_BOND':
        if m.get('currency')!='CNY' or m.get('credit_quality') not in {'GOVERNMENT','POLICY_BANK','HIGH_GRADE'}:return result
        duration={'MEDIUM_GOV_POLICY_BOND':'MEDIUM','LONG_GOV_BOND':'LONG','SHORT_BOND':'SHORT'}[leaf]
        if m.get('duration_class')!=duration:return result
        if leaf=='LONG_GOV_BOND' and m.get('credit_quality')!='GOVERNMENT':return result
        if leaf=='MEDIUM_GOV_POLICY_BOND' and m.get('credit_quality') not in {'GOVERNMENT','POLICY_BANK'}:return result
    if leaf=='DOMESTIC_GOLD_ETF':
        if m.get('exposure_kind')!='PHYSICAL_GOLD':return result
        if m.get('vehicle') not in {'DOMESTIC_GOLD_ETF','GOLD_ETF_FEEDER'}:return result
        if m.get('vehicle')=='GOLD_ETF_FEEDER' and not m.get('holdings'):return result
    if leaf=='MONEY_ULTRASHORT_CASH':
        if m.get('vehicle') not in {'CASH','MONEY_MARKET','ULTRASHORT_BOND'}:return result
        if m.get('vehicle')=='ULTRASHORT_BOND' and m.get('duration_class')!='ULTRASHORT':return result
    result.update(bucket=PARENTS[leaf],leaf=leaf,confidence='HIGH',
                  lookthrough_status='VERIFIED_LOOKTHROUGH' if m.get('holdings') else 'VERIFIED_METADATA')
    return result


def aggregate(positions, as_of):
    top={k:D(0) for k in TOP_LEVEL_LABELS};leaves={k:D(0) for k in PARENTS}
    total=D(0);unknown=D(0);rows=[];seen=set();themes={};missing=False
    for p in positions:
        symbol=p['symbol']
        if symbol in seen:raise ValueError('Duplicate strategic asset: '+symbol)
        seen.add(symbol)
        if p.get('value') is None:missing=True;value=D(0)
        else:value=nonnegative(p['value'])
        total+=value
        metadata=p.get('metadata') or {}
        # RC2 FOF/managed-portfolio path. A parent with explicitly dated
        # look-through is replaced by its components; it is never counted too.
        if metadata.get('holdings') is not None and (
                'lookthrough_complete' in metadata or metadata.get('lookthrough_as_of')):
            base=resolve(p.get('category',''),p.get('subtype',''),p.get('name',''),metadata,as_of)
            try:
                valid_parent=(metadata.get('verified') is True and metadata.get('source') and
                    utc(metadata['available_at'])<=utc(as_of)<=utc(metadata['valid_until']) and
                    bool(metadata.get('lookthrough_as_of')) and
                    _evidence_not_future(metadata.get('lookthrough_as_of'),as_of))
            except (ValueError,KeyError,TypeError):valid_parent=False
            if not valid_parent:
                unknown+=value;rows.append(dict(symbol=symbol,value=value,**base));continue
            holdings=metadata.get('holdings') or []
            component_seen=set();weight_sum=D(0);component_rows=[]
            for item in holdings:
                child_symbol=str(item.get('symbol') or '').strip()
                if not child_symbol or child_symbol in component_seen:
                    raise ValueError('Duplicate or missing look-through component: '+child_symbol)
                component_seen.add(child_symbol)
                weight=nonnegative(item['weight'])
                if weight>D(1):raise ValueError('Look-through weight exceeds 100%')
                weight_sum+=weight
                if weight_sum>D(1):raise ValueError('Look-through weights exceed 100%')
                child_meta=item.get('metadata') or {}
                if (item.get('as_of') and (item.get('as_of')!=metadata.get('lookthrough_as_of') or
                                           not _evidence_not_future(item.get('as_of'),as_of))):
                    child_meta={}
                result=resolve(name=item.get('name',''),metadata=child_meta,as_of=as_of)
                child_value=value*weight
                if result['bucket']=='UNCLASSIFIED':unknown+=child_value
                else:top[result['bucket']]+=child_value;leaves[result['leaf']]+=child_value
                if result['theme']:themes[result['theme']]=themes.get(result['theme'],D(0))+child_value
                component_rows.append(dict(symbol=f'{symbol}>{child_symbol}',parent_symbol=symbol,
                    weight=weight,value=child_value,**result))
            if metadata.get('lookthrough_complete') is True and weight_sum!=D(1):
                raise ValueError('Complete look-through weights must equal 100%')
            gap=value*(D(1)-weight_sum)
            if gap:
                unknown+=gap
                component_rows.append(dict(symbol=f'{symbol}>UNCLASSIFIED',parent_symbol=symbol,
                    weight=D(1)-weight_sum,value=gap,bucket='UNCLASSIFIED',leaf='UNCLASSIFIED',
                    confidence='UNKNOWN',lookthrough_status='REVIEW_REQUIRED',theme=None,
                    source=metadata.get('source')))
            rows.extend(component_rows)
            continue
        result=resolve(p.get('category',''),p.get('subtype',''),p.get('name',''),metadata,as_of)
        if result['bucket']=='UNCLASSIFIED':unknown+=value
        else:top[result['bucket']]+=value;leaves[result['leaf']]+=value
        if result['theme']:themes[result['theme']]=themes.get(result['theme'],D(0))+value
        rows.append(dict(symbol=symbol,value=value,**result))
    coverage=(total-unknown)/total if total and not missing else D(0)
    return dict(values=top,leaf_values=leaves,allocation={k:v/total if total else D(0) for k,v in top.items()},
                leaf_allocation={k:v/total if total else D(0) for k,v in leaves.items()},
                total=total,coverage=coverage,unclassified_value=unknown,rows=rows,
                missing_values=missing,single_theme_weight=max(themes.values(),default=D(0))/total if total else D(0),
                all_theme_weight=sum(themes.values())/total if total else D(0))


class StrategicBucketResolver:
    resolve=staticmethod(resolve)
    aggregate=staticmethod(aggregate)
