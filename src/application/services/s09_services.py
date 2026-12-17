"""S09 bounded real-asset read models over the existing fixed-asset registry.

Valuations are evidence, not canonical transactions.  No read repairs, posts,
or automatically changes the Frozen Financial Truth computation.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import json

from sqlalchemy import and_, or_, select

from src.application.services.s04_services import _scope
from src.application.services.asset_read_batch import lifecycle_evidence_batch, latest_valuation_batch
from src.models.entities import FixedAsset, FixedAssetValuation, LiabilityAccount, Person
from src.services.fixed_assets import (
    fixed_asset_state_at, future_economic_valuation_ids,
    verified_valuation_has_transaction,
)
from src.services.ledger import valid_day


MAX_PAGE = 200


def _cutoff(value: str) -> str:
    text = str(value)
    if len(text) == 10:
        valid_day(text)
        return text + "T23:59:59.999999+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timezone-aware cutoff required")
    return parsed.astimezone(timezone.utc).isoformat()


def _validated_page(limit: int, cursor: int) -> None:
    if not 1 <= limit <= MAX_PAGE or cursor < 0:
        raise ValueError("bounded page requires limit 1..200 and nonnegative cursor")


class S09ApplicationService:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def _links(session, asset, knowledge_cutoff: str | None) -> dict:
        try:
            profile = json.loads(asset.profile_json or "{}")
        except (TypeError, ValueError):
            return {"status": "REVIEW_REQUIRED", "liability_ids": []}
        if not isinstance(profile, dict) or "linked_liability_ids" not in profile:
            return {"status": "UNKNOWN", "liability_ids": []}
        ids = profile["linked_liability_ids"]
        if (not isinstance(ids, list) or len(ids) > 20 or
                any(type(value) is not int or value <= 0 for value in ids) or
                len(ids) != len(set(ids))):
            return {"status": "REVIEW_REQUIRED", "liability_ids": []}
        if not ids:
            return {"status": "UNKNOWN" if knowledge_cutoff else "MANUAL_DECLARED",
                    "liability_ids": []}
        linked = session.execute(select(
            LiabilityAccount.id, LiabilityAccount.owner_id, LiabilityAccount.currency,
            LiabilityAccount.created_at).where(
            LiabilityAccount.id.in_(ids)).limit(21)).all()
        if len(linked) != len(ids) or any(
            owner != asset.owner_id or currency != asset.currency
            for _, owner, currency, _ in linked
        ):
            # A foreign or missing ID is a contradiction even under a
            # historical knowledge cutoff. Never expose its identity.
            return {"status": "REVIEW_REQUIRED", "liability_ids": []}
        if knowledge_cutoff is not None:
            # profile_json has no append-only declaration timestamp; today's
            # manual link cannot be projected backward as historical knowledge.
            return {"status": "UNKNOWN", "liability_ids": []}
        return {"status": "MANUAL_DECLARED", "liability_ids": sorted(ids)}

    @staticmethod
    def _sources(valuation) -> tuple[list[str], bool]:
        if valuation is None:
            return [], True
        try:
            sources = json.loads(valuation.valuation_sources or "[]")
        except (TypeError, ValueError):
            return [], False
        if (not isinstance(sources, list) or not sources or
                any(not isinstance(item, str) or not item.strip() for item in sources)):
            return [], False
        return sources, True

    @staticmethod
    def _valuation(session, asset_id: int, day: str, knowledge_cutoff: str | None,
                   excluded_ids: set[int] | None = None):
        query = select(FixedAssetValuation).where(
            FixedAssetValuation.asset_id == asset_id,
            FixedAssetValuation.valuation_as_of <= day)
        if excluded_ids:
            query = query.where(FixedAssetValuation.id.not_in(excluded_ids))
        if knowledge_cutoff is not None:
            query = query.where(FixedAssetValuation.created_at <= knowledge_cutoff)
        return session.scalar(query.order_by(
            FixedAssetValuation.valuation_as_of.desc(),
            FixedAssetValuation.id.desc()).limit(1))

    @staticmethod
    def _valuation_quality(valuation, day: str) -> str:
        if valuation is None:
            return "UNKNOWN"
        status = valuation.valuation_status
        if status not in {"VERIFIED", "OFFICIAL", "UNKNOWN"}:
            if (date.fromisoformat(day) - date.fromisoformat(valuation.valuation_as_of)).days > 180:
                return "STALE"
        return status

    def list_assets(self, *, scope: str, economic_as_of: str,
                    knowledge_as_of: str | None = None, currency: str = "CNY",
                    limit: int = 100, cursor: int = 0) -> dict:
        _validated_page(limit, cursor)
        scope = _scope(scope)
        day = valid_day(str(economic_as_of)[:10])
        economic_cutoff = _cutoff(economic_as_of)
        knowledge_cutoff = _cutoff(knowledge_as_of) if knowledge_as_of else None
        with self.db.session() as session:
            rows = session.scalars(select(FixedAsset).join(
                Person, Person.id == FixedAsset.owner_id).where(
                Person.scope == scope, FixedAsset.currency == currency,
                FixedAsset.id > cursor).order_by(FixedAsset.id).limit(limit + 1)).all()
            page = rows[:limit]
            next_cursor = page[-1].id if len(rows) > limit else None
            items = []
            evidence = lifecycle_evidence_batch(session, [asset.id for asset in page], scope)
            states = {}
            exclusions = {}
            conflicts = {}
            for asset in page:
                states[asset.id] = fixed_asset_state_at(
                    session, asset, scope, economic_cutoff, knowledge_cutoff,
                    evidence_rows=evidence[asset.id])
                if states[asset.id] not in {"NOT_YET_ACQUIRED", "NOT_YET_KNOWN"}:
                    exclusions[asset.id], conflicts[asset.id] = future_economic_valuation_ids(
                        session, asset, scope, economic_cutoff, knowledge_cutoff,
                        evidence_rows=evidence[asset.id])
            valuations = latest_valuation_batch(session,
                [identifier for identifier in exclusions if not conflicts[identifier]],
                day, knowledge_cutoff, exclusions)
            for asset in page:
                lifecycle = states[asset.id]
                if lifecycle in {"NOT_YET_ACQUIRED", "NOT_YET_KNOWN"}:
                    continue
                valuation_link_conflict = conflicts[asset.id]
                valuation = valuations.get(asset.id)
                quality = self._valuation_quality(valuation, day)
                links = self._links(session, asset, knowledge_cutoff)
                sources, evidence_valid = self._sources(valuation)
                if (valuation is not None and evidence_valid and
                        not verified_valuation_has_transaction(
                            session, asset, valuation, scope)):
                    evidence_valid = False
                if (lifecycle == "REVIEW_REQUIRED" or valuation_link_conflict or
                        links["status"] == "REVIEW_REQUIRED"
                        or not evidence_valid):
                    contribution = None
                    quality = "REVIEW_REQUIRED"
                elif lifecycle == "SOLD":
                    contribution = None  # disposed, not an owned balance at this cutoff
                else:
                    contribution = valuation.market_value if valuation else None
                items.append({
                    "id": asset.id, "name": asset.name, "asset_type": asset.asset_type,
                    "asset_subtype": asset.asset_subtype, "owner_id": asset.owner_id,
                    "scope": scope, "currency": asset.currency,
                    "purchase_date": asset.purchase_date,
                    "purchase_cost": asset.purchase_cost,
                    "lifecycle": lifecycle,
                    "valuation_id": valuation.id if valuation else None,
                    "valuation_as_of": valuation.valuation_as_of if valuation else None,
                    "market_value": valuation.market_value if valuation else None,
                    "market_value_low": valuation.market_value_low if valuation else None,
                    "market_value_high": valuation.market_value_high if valuation else None,
                    "valuation_sources": sources,
                    "data_quality": quality,
                    "net_worth_contribution": contribution,
                    "linked_liabilities": links,
                })
            return {"items": items, "limit": limit, "cursor": cursor,
                    "next_cursor": next_cursor, "scanned": len(rows),
                    "scope": scope, "currency": currency,
                    "economic_as_of": economic_as_of,
                    "knowledge_as_of": knowledge_as_of,
                    "truth_mode": ("HISTORICAL_KNOWLEDGE_TRUTH" if knowledge_cutoff else
                                   "RESTATED_ECONOMIC_TRUTH")}

    def valuation_history(self, *, asset_id: int, scope: str,
                          economic_as_of: str, knowledge_as_of: str | None = None,
                          limit: int = 100, cursor: int = 0) -> dict:
        _validated_page(limit, cursor)
        scope = _scope(scope)
        day = valid_day(str(economic_as_of)[:10])
        economic_cutoff = _cutoff(economic_as_of)
        knowledge_cutoff = _cutoff(knowledge_as_of) if knowledge_as_of else None
        with self.db.session() as session:
            asset = session.scalar(select(FixedAsset).join(
                Person, Person.id == FixedAsset.owner_id).where(
                FixedAsset.id == asset_id, Person.scope == scope).limit(1))
            if asset is None or (knowledge_cutoff and asset.created_at > knowledge_cutoff):
                raise LookupError("asset unavailable in requested scope/knowledge cutoff")
            lifecycle = fixed_asset_state_at(
                session, asset, scope, economic_cutoff, knowledge_cutoff)
            if lifecycle in {"NOT_YET_ACQUIRED", "NOT_YET_KNOWN"}:
                return {"asset_id": asset_id, "items": [], "limit": limit,
                        "cursor": cursor, "next_cursor": None, "scanned": 0,
                        "economic_as_of": economic_as_of,
                        "knowledge_as_of": knowledge_as_of}
            if lifecycle == "REVIEW_REQUIRED":
                raise ValueError("REVIEW_REQUIRED: fixed-asset lifecycle is contradictory")
            excluded_ids, valuation_link_conflict = future_economic_valuation_ids(
                session, asset, scope, economic_cutoff, knowledge_cutoff)
            if valuation_link_conflict:
                raise ValueError("REVIEW_REQUIRED: economic valuation linkage is ambiguous")
            query = select(FixedAssetValuation).where(
                FixedAssetValuation.asset_id == asset_id,
                FixedAssetValuation.valuation_as_of <= day,
                FixedAssetValuation.id > cursor)
            if excluded_ids:
                query = query.where(FixedAssetValuation.id.not_in(excluded_ids))
            if knowledge_cutoff is not None:
                query = query.where(FixedAssetValuation.created_at <= knowledge_cutoff)
            rows = session.scalars(query.order_by(FixedAssetValuation.id).limit(limit + 1)).all()
            page = rows[:limit]
            items = []
            for row in page:
                sources, evidence_valid = self._sources(row)
                if evidence_valid and not verified_valuation_has_transaction(
                        session, asset, row, scope):
                    evidence_valid = False
                previous = session.scalar(select(FixedAssetValuation).where(
                    FixedAssetValuation.asset_id == asset_id,
                    or_(FixedAssetValuation.valuation_as_of < row.valuation_as_of,
                        and_(FixedAssetValuation.valuation_as_of == row.valuation_as_of,
                             FixedAssetValuation.id < row.id)),
                    *([FixedAssetValuation.id.not_in(excluded_ids)]
                      if excluded_ids else []),
                    *([FixedAssetValuation.created_at <= knowledge_cutoff]
                      if knowledge_cutoff is not None else [])).order_by(
                    FixedAssetValuation.valuation_as_of.desc(),
                    FixedAssetValuation.id.desc()).limit(1))
                previous_valid = self._sources(previous)[1]
                change = (row.market_value - previous.market_value
                          if evidence_valid and previous is not None and previous_valid else None)
                trend = ("APPRECIATION" if change is not None and change > 0 else
                         "DEPRECIATION" if change is not None and change < 0 else
                         "UNCHANGED" if change is not None else "UNKNOWN")
                items.append({
                "id": row.id, "market_value": row.market_value,
                "delta_from_previous_economic_valuation": change,
                "valuation_trend": trend,
                "market_value_low": row.market_value_low,
                "market_value_high": row.market_value_high,
                "valuation_status": row.valuation_status,
                "confidence_grade": row.confidence_grade,
                "sources": sources,
                "evidence_status": "AVAILABLE" if evidence_valid else "REVIEW_REQUIRED",
                "valuation_as_of": row.valuation_as_of,
                "recorded_at": row.created_at,
                "manual_override": row.manual_override,
                })
            return {"asset_id": asset_id, "items": items,
                "limit": limit, "cursor": cursor,
                "next_cursor": page[-1].id if len(rows) > limit else None,
                "scanned": len(rows), "economic_as_of": economic_as_of,
                "knowledge_as_of": knowledge_as_of}
