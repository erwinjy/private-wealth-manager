"""Bounded retrieval only: financial/lifecycle decisions remain in existing core.

The exact canonical-JSON ID predicate is inherited from fixed_assets. No JSON
reinterpretation, accounting model, schema change, or read-time write is added.
"""
from sqlalchemy import String, and_, case, cast, func, literal, or_, select, union_all

from src.models.entities import CanonicalTransaction, FixedAssetValuation, FundFlowRelation


RELATION_LIMITS = {"FIXED_ASSET_PURCHASE": 2, "FIXED_ASSET_DISPOSAL": 2,
                   "ASSET_REVALUATION": 201}


def lifecycle_evidence_batch(session, asset_ids, scope):
    ids = sorted(set(asset_ids))
    if len(ids) > 200 or any(type(identifier) is not int or identifier <= 0 for identifier in ids):
        raise ValueError("asset evidence batch requires at most 200 positive IDs")
    result = {identifier: {kind: [] for kind in RELATION_LIMITS} for identifier in ids}
    if not ids:
        return result
    requested = union_all(*(select(literal(identifier).label("asset_id")) for identifier in ids)).subquery()
    marker = literal('%"fixed_asset_id":') + cast(requested.c.asset_id, String)
    ranked = select(
        requested.c.asset_id, FundFlowRelation.relation_type,
        CanonicalTransaction.effective_at, CanonicalTransaction.recorded_at,
        FundFlowRelation.metadata_json,
        func.row_number().over(partition_by=(requested.c.asset_id, FundFlowRelation.relation_type),
                               order_by=FundFlowRelation.id).label("ordinal"),
    ).select_from(FundFlowRelation).join(CanonicalTransaction,
        CanonicalTransaction.id == FundFlowRelation.transaction_id).join(requested, or_(
            FundFlowRelation.metadata_json.like(marker + literal(',%')),
            FundFlowRelation.metadata_json.like(marker + literal('}%')))).where(
        CanonicalTransaction.scope == scope,
        FundFlowRelation.relation_type.in_(tuple(RELATION_LIMITS))).subquery()
    maximum = case(*[(ranked.c.relation_type == kind, cap)
                     for kind, cap in RELATION_LIMITS.items()], else_=0)
    rows = session.execute(select(ranked).where(ranked.c.ordinal <= maximum).limit(len(ids) * 205)).all()
    for identifier, kind, effective, recorded, metadata, _ in rows:
        result[identifier][kind].append((effective, recorded, metadata))
    return result


def latest_valuation_batch(session, asset_ids, day, knowledge_cutoff, excluded):
    ids = sorted(set(asset_ids))
    if len(ids) > 200:
        raise ValueError("valuation batch exceeds bounded asset page")
    if not ids:
        return {}
    query = select(FixedAssetValuation.id, FixedAssetValuation.asset_id,
        func.row_number().over(partition_by=FixedAssetValuation.asset_id,
            order_by=(FixedAssetValuation.valuation_as_of.desc(), FixedAssetValuation.id.desc())).label("ordinal")
    ).where(FixedAssetValuation.asset_id.in_(ids), FixedAssetValuation.valuation_as_of <= day)
    excluded_ids = sorted(set().union(*(excluded.get(identifier, set()) for identifier in ids)))
    if excluded_ids:
        query = query.where(FixedAssetValuation.id.not_in(excluded_ids))
    if knowledge_cutoff is not None:
        query = query.where(FixedAssetValuation.created_at <= knowledge_cutoff)
    ranked = query.subquery()
    rows = session.scalars(select(FixedAssetValuation).join(ranked,
        ranked.c.id == FixedAssetValuation.id).where(ranked.c.ordinal == 1).limit(len(ids))).all()
    return {row.asset_id: row for row in rows}
