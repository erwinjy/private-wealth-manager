"""Deterministic fixed-asset registry and append-only valuation evidence."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import json

from sqlalchemy import or_, select

from src.models.entities import (Account, AuditLog, CanonicalTransaction, FixedAsset,
    FixedAssetValuation, FundFlowRelation, JournalEntry, Person, Snapshot, now)
from src.services.ledger import decimal_value, valid_day


ASSET_TYPES = {"REAL_ESTATE", "VEHICLE", "CAMERA_GEAR", "ELECTRONICS", "COLLECTIBLE", "OTHER"}
VALUATION_STATUSES = {
    "VERIFIED", "OFFICIAL", "MARKET_EVIDENCE_HIGH", "MARKET_EVIDENCE",
    "MARKET_ESTIMATED", "ESTIMATED", "ESTIMATED_MODEL", "STALE", "UNKNOWN",
}
CONFIDENCE_GRADES = {"A", "A-", "B+", "B", "B-", "C", "D"}
AUTO_STATUSES = {"MARKET_EVIDENCE_HIGH", "MARKET_EVIDENCE", "MARKET_ESTIMATED",
                 "ESTIMATED", "ESTIMATED_MODEL", "STALE", "UNKNOWN"}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _aware(value):
    instant = datetime.fromisoformat(str(value))
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("固定资产生命周期需要带时区的时间证据")
    return instant.astimezone(timezone.utc)


def fixed_asset_state_at(session, asset, scope, as_of, knowledge_as_of=None, *, evidence_rows=None):
    """Reconstruct lifecycle from the existing immutable disposal relation.

    The mutable current ``FixedAsset.status`` is not historical evidence.
    Missing or duplicate disposal provenance is a contradiction, never zero.
    """
    day = valid_day(str(as_of)[:10])
    if asset.purchase_date and asset.purchase_date > day:
        return "NOT_YET_ACQUIRED"
    knowledge = _aware(knowledge_as_of) if knowledge_as_of is not None else None
    if knowledge is not None and _aware(asset.created_at) > knowledge:
        return "NOT_YET_KNOWN"
    asset_id = int(asset.id)
    cutoff = _aware(str(as_of)) if len(str(as_of)) > 10 else _aware(day + "T23:59:59.999999+00:00")
    # Purchase/disposal relations write canonical JSON with sorted keys. The
    # trailing comma or brace makes this an exact ID, not a prefix match.
    marker = f'%"fixed_asset_id":{asset_id}'
    purchases = (evidence_rows["FIXED_ASSET_PURCHASE"] if evidence_rows is not None else session.execute(select(
        CanonicalTransaction.effective_at, CanonicalTransaction.recorded_at,
        FundFlowRelation.metadata_json,
    ).join(FundFlowRelation,
           FundFlowRelation.transaction_id == CanonicalTransaction.id).where(
        CanonicalTransaction.scope == scope,
        FundFlowRelation.relation_type == "FIXED_ASSET_PURCHASE",
        or_(FundFlowRelation.metadata_json.like(marker + ',%'),
            FundFlowRelation.metadata_json.like(marker + '}%')),
    ).limit(2)).all())
    if len(purchases) > 1:
        return "REVIEW_REQUIRED"
    if purchases:
        purchase_effective, purchase_recorded, purchase_metadata = purchases[0]
        try:
            if json.loads(purchase_metadata).get("fixed_asset_id") != asset_id:
                return "REVIEW_REQUIRED"
        except (TypeError, ValueError):
            return "REVIEW_REQUIRED"
        if _aware(purchase_effective) > cutoff:
            return "NOT_YET_ACQUIRED"
        if knowledge is not None and _aware(purchase_recorded) > knowledge:
            return "NOT_YET_KNOWN"
    query = select(CanonicalTransaction.effective_at, CanonicalTransaction.recorded_at).join(
        FundFlowRelation, FundFlowRelation.transaction_id == CanonicalTransaction.id).where(
        CanonicalTransaction.scope == scope,
        FundFlowRelation.relation_type == "FIXED_ASSET_DISPOSAL",
        or_(FundFlowRelation.metadata_json.like(marker + ',%'),
            FundFlowRelation.metadata_json.like(marker + '}%')),
    ).limit(2)
    sales = ([(row[0], row[1]) for row in evidence_rows["FIXED_ASSET_DISPOSAL"]]
             if evidence_rows is not None else session.execute(query).all())
    if len(sales) > 1:
        return "REVIEW_REQUIRED"
    if not sales:
        return "ACTIVE" if asset.status == "ACTIVE" else "REVIEW_REQUIRED"
    effective_at, recorded_at = sales[0]
    if _aware(effective_at) <= cutoff and (knowledge is None or _aware(recorded_at) <= knowledge):
        return "SOLD"
    return "ACTIVE"


def future_disposal_valuation_id(session, asset, scope, as_of, knowledge_as_of=None, *, evidence_rows=None):
    """Exclude a sale-price valuation until its disposal is effective and known.

    Schema 14 stores valuation dates, not intraday effective times.  The
    existing disposal relation supplies that time and links the sale valuation.
    Older relations without the link are resolved only by a unique exact match;
    ambiguous legacy evidence fails closed instead of leaking a future price.
    """
    cutoff = (_aware(str(as_of)) if len(str(as_of)) > 10 else
              _aware(valid_day(str(as_of)) + "T23:59:59.999999+00:00"))
    knowledge = _aware(knowledge_as_of) if knowledge_as_of is not None else None
    marker = f'%"fixed_asset_id":{int(asset.id)}'
    rows = (evidence_rows["FIXED_ASSET_DISPOSAL"] if evidence_rows is not None else session.execute(select(
        CanonicalTransaction.effective_at, CanonicalTransaction.recorded_at,
        FundFlowRelation.metadata_json,
    ).join(FundFlowRelation,
           FundFlowRelation.transaction_id == CanonicalTransaction.id).where(
        CanonicalTransaction.scope == scope,
        FundFlowRelation.relation_type == "FIXED_ASSET_DISPOSAL",
        or_(FundFlowRelation.metadata_json.like(marker + ',%'),
            FundFlowRelation.metadata_json.like(marker + '}%')),
    ).limit(2)).all())
    if len(rows) > 1:
        return None, True
    if not rows:
        return None, False
    effective_at, recorded_at, raw_metadata = rows[0]
    if _aware(effective_at) <= cutoff and (
            knowledge is None or _aware(recorded_at) <= knowledge):
        return None, False
    try:
        metadata = json.loads(raw_metadata)
        if metadata.get("fixed_asset_id") != int(asset.id):
            return None, True
        sale_day = str(effective_at)[:10]
        linked_id = metadata.get("sale_valuation_id")
        if linked_id is not None:
            if type(linked_id) is not int or linked_id <= 0:
                return None, True
            row = session.get(FixedAssetValuation, linked_id)
            if (row is None or row.asset_id != asset.id or
                    row.valuation_as_of != sale_day or
                    row.market_value != Decimal(str(metadata["sale_price"]))):
                return None, True
            return linked_id, False
        # RC21/RC22 historical relations did not store the valuation ID.
        # Their sale writer used this exact one-element source list.
        matches = session.scalars(select(FixedAssetValuation).where(
            FixedAssetValuation.asset_id == asset.id,
            FixedAssetValuation.valuation_as_of == sale_day,
            FixedAssetValuation.market_value == Decimal(str(metadata["sale_price"])),
            FixedAssetValuation.valuation_status == "VERIFIED",
            FixedAssetValuation.valuation_sources == _json(["VERIFIED_TRANSACTION_PRICE"]),
        ).limit(2)).all()
        if len(matches) != 1:
            return None, True
        return matches[0].id, False
    except (TypeError, ValueError, KeyError, ArithmeticError):
        return None, True


def future_economic_valuation_ids(session, asset, scope, as_of, knowledge_as_of=None, *, evidence_rows=None):
    """IDs whose valuation date precedes their transaction's real timestamp.

    A date-only valuation is not intraday authority for a future disposal or
    revaluation. Transaction relations already carry the exact economic and
    recorded instants; no new schema or synthetic valuation event is needed.
    """
    sale_id, contradiction = future_disposal_valuation_id(
        session, asset, scope, as_of, knowledge_as_of, evidence_rows=evidence_rows)
    excluded = {sale_id} if sale_id is not None else set()
    if contradiction:
        return excluded, True
    cutoff = (_aware(str(as_of)) if len(str(as_of)) > 10 else
              _aware(valid_day(str(as_of)) + "T23:59:59.999999+00:00"))
    knowledge = _aware(knowledge_as_of) if knowledge_as_of is not None else None
    marker = f'%"fixed_asset_id":{int(asset.id)}'
    rows = (evidence_rows["ASSET_REVALUATION"] if evidence_rows is not None else session.execute(select(
        CanonicalTransaction.effective_at, CanonicalTransaction.recorded_at,
        FundFlowRelation.metadata_json,
    ).join(FundFlowRelation,
           FundFlowRelation.transaction_id == CanonicalTransaction.id).where(
        CanonicalTransaction.scope == scope,
        FundFlowRelation.relation_type == "ASSET_REVALUATION",
        or_(FundFlowRelation.metadata_json.like(marker + ',%'),
            FundFlowRelation.metadata_json.like(marker + '}%')),
    ).limit(201)).all())
    if len(rows) > 200:
        return excluded, True
    for effective_at, recorded_at, raw_metadata in rows:
        if (_aware(effective_at) <= cutoff and
                (knowledge is None or _aware(recorded_at) <= knowledge)):
            continue
        try:
            metadata = json.loads(raw_metadata)
            valuation_id = metadata["valuation_id"]
            if (metadata.get("fixed_asset_id") != int(asset.id) or
                    type(valuation_id) is not int or valuation_id <= 0):
                return excluded, True
            valuation = session.get(FixedAssetValuation, valuation_id)
            if (valuation is None or valuation.asset_id != asset.id or
                    valuation.valuation_as_of != str(effective_at)[:10]):
                return excluded, True
            excluded.add(valuation_id)
        except (TypeError, ValueError, KeyError):
            return excluded, True
    return excluded, False


def verified_valuation_has_transaction(session, asset, valuation, scope):
    """A source label alone cannot turn an estimate into verified evidence."""
    if valuation.valuation_status != "VERIFIED" or valuation.manual_override:
        return True
    if (valuation.valuation_sources != _json(["VERIFIED_TRANSACTION_PRICE"]) or
            valuation.source_count != 1):
        return False
    marker = f'%"fixed_asset_id":{int(asset.id)}'
    matches = session.execute(select(
        CanonicalTransaction.effective_at, FundFlowRelation.relation_type,
        FundFlowRelation.metadata_json, JournalEntry.id,
    ).join(FundFlowRelation,
           FundFlowRelation.transaction_id == CanonicalTransaction.id).join(
        JournalEntry, JournalEntry.transaction_id == CanonicalTransaction.id).where(
        CanonicalTransaction.scope == scope,
        FundFlowRelation.relation_type.in_((
            "FIXED_ASSET_PURCHASE", "FIXED_ASSET_DISPOSAL")),
        or_(FundFlowRelation.metadata_json.like(marker + ',%'),
            FundFlowRelation.metadata_json.like(marker + '}%')),
    ).limit(21)).all()
    if len(matches) > 20:
        return False
    linked = 0
    for effective_at, relation_type, raw_metadata, _ in matches:
        try:
            metadata = json.loads(raw_metadata)
            if metadata.get("fixed_asset_id") != int(asset.id):
                continue
            value_field = ("asset_amount" if relation_type == "FIXED_ASSET_PURCHASE"
                           else "sale_price")
            linked_id = metadata.get("valuation_id", metadata.get("sale_valuation_id"))
            if linked_id is not None:
                if type(linked_id) is not int or linked_id != valuation.id:
                    continue
            else:
                # Historical relations omit the ID. Exact economic attributes
                # are insufficient when a duplicate valuation can borrow the
                # same transaction, so require one unique candidate row.
                candidates = session.scalars(select(FixedAssetValuation.id).where(
                    FixedAssetValuation.asset_id == asset.id,
                    FixedAssetValuation.valuation_as_of == str(effective_at)[:10],
                    FixedAssetValuation.market_value == Decimal(str(metadata[value_field])),
                    FixedAssetValuation.valuation_status == "VERIFIED",
                    FixedAssetValuation.valuation_sources == _json(
                        ["VERIFIED_TRANSACTION_PRICE"]),
                ).limit(2)).all()
                if len(candidates) != 1 or candidates[0] != valuation.id:
                    continue
            if (str(effective_at)[:10] == valuation.valuation_as_of and
                    Decimal(str(metadata[value_field])) == valuation.market_value):
                linked += 1
        except (TypeError, ValueError, KeyError, ArithmeticError):
            continue
    return linked == 1


class FixedAssetService:
    def __init__(self, db):
        self.db = db

    def add_asset(self, name, asset_type, *, scope="personal", owner_id=None,
                  asset_subtype="", brand="", model="", purchase_date=None,
                  purchase_cost=None, currency="CNY", profile=None):
        name = str(name).strip()
        if not name:
            raise ValueError("固定资产名称不能为空")
        if asset_type not in ASSET_TYPES:
            raise ValueError("不支持的固定资产类型")
        if purchase_date:
            purchase_date = valid_day(purchase_date)
        cost = decimal_value(purchase_cost, nonnegative=True)
        with self.db.session() as session:
            owner = session.get(Person, owner_id) if owner_id else session.scalar(
                select(Person).where(Person.scope == scope, Person.code == "ME"))
            if not owner or owner.scope != scope:
                raise ValueError("固定资产所有人不属于当前账套")
            row = FixedAsset(owner_id=owner.id, name=name, asset_type=asset_type,
                asset_subtype=str(asset_subtype or "").strip(), brand=str(brand or "").strip(),
                model=str(model or "").strip(), purchase_date=purchase_date,
                purchase_cost=cost, currency=currency, profile_json=_json(profile or {}))
            session.add(row); session.flush()
            session.add(AuditLog(action="CREATE_FIXED_ASSET", payload=_json({
                "asset_id": row.id, "asset_type": asset_type, "scope": scope})))
            return row.id

    @staticmethod
    def _latest(session, asset_id, as_of=None):
        query = select(FixedAssetValuation).where(FixedAssetValuation.asset_id == asset_id)
        if as_of:
            query = query.where(FixedAssetValuation.valuation_as_of <= valid_day(as_of))
        return session.scalar(query.order_by(
            FixedAssetValuation.valuation_as_of.desc(), FixedAssetValuation.id.desc()).limit(1))

    def record_valuation(self, asset_id, as_of, market_value, *, low=None, high=None,
                         liquidation_value=None, quick_sale_value=None,
                         status="MARKET_ESTIMATED", confidence="D", sources=None,
                         manual_override=False, manual_override_reason=""):
        as_of = valid_day(as_of)
        value = decimal_value(market_value, nonnegative=True)
        low = decimal_value(low, nonnegative=True)
        high = decimal_value(high, nonnegative=True)
        liquidation = decimal_value(liquidation_value, nonnegative=True)
        quick = decimal_value(quick_sale_value, nonnegative=True)
        if value is None:
            raise ValueError("估值不能为空")
        if status not in VALUATION_STATUSES or confidence not in CONFIDENCE_GRADES:
            raise ValueError("估值状态或可信度无效")
        if low is not None and high is not None and not low <= value <= high:
            raise ValueError("中心估值必须位于估值区间内")
        if manual_override and not str(manual_override_reason).strip():
            raise ValueError("锁定人工估值必须填写原因")
        sources = list(sources or [])
        if status == "VERIFIED" and not (manual_override or "VERIFIED_TRANSACTION_PRICE" in sources):
            raise ValueError("自动估值不能标记为 VERIFIED")
        with self.db.session() as session:
            asset = session.get(FixedAsset, asset_id)
            if not asset or asset.status != "ACTIVE":
                raise ValueError("固定资产不存在或已停用")
            current = self._latest(session, asset_id)
            if (current and current.manual_override and not manual_override and
                    "VERIFIED_TRANSACTION_PRICE" not in sources):
                raise ValueError("最新估值已人工锁定，自动估值不能静默覆盖")
            row = FixedAssetValuation(asset_id=asset_id, market_value=value,
                market_value_low=low, market_value_high=high,
                liquidation_value=liquidation, quick_sale_value=quick,
                valuation_status=status, confidence_grade=confidence,
                source_count=len(sources), valuation_sources=_json(sources),
                valuation_as_of=as_of, manual_override=manual_override,
                manual_override_reason=str(manual_override_reason or "").strip())
            session.add(row); session.flush()
            session.add(AuditLog(action="RECORD_FIXED_ASSET_VALUATION", payload=_json({
                "asset_id": asset_id, "valuation_id": row.id, "status": status,
                "manual_override": manual_override, "as_of": as_of})))
            return row.id

    def assets(self, scope="personal", as_of=None, currency="CNY"):
        as_of = valid_day(as_of or date.today().isoformat())
        today = date.fromisoformat(as_of)
        with self.db.session() as session:
            rows = session.scalars(select(FixedAsset).join(Person).where(
                Person.scope == scope,
                FixedAsset.currency == currency).order_by(FixedAsset.asset_type, FixedAsset.id)).all()
            result = []
            for asset in rows:
                lifecycle = fixed_asset_state_at(session, asset, scope, as_of)
                if lifecycle == "REVIEW_REQUIRED":
                    raise ValueError("固定资产处置证据与当前状态矛盾，需要人工复核")
                if lifecycle != "ACTIVE":
                    continue
                valuation = self._latest(session, asset.id, as_of)
                status = valuation.valuation_status if valuation else "UNKNOWN"
                if valuation and status not in {"VERIFIED", "OFFICIAL", "UNKNOWN"}:
                    age = (today - date.fromisoformat(valuation.valuation_as_of)).days
                    if age > 180:
                        status = "STALE"
                result.append({
                    "id": asset.id, "asset_type": asset.asset_type,
                    "asset_subtype": asset.asset_subtype, "name": asset.name,
                    "brand": asset.brand, "model": asset.model,
                    "purchase_date": asset.purchase_date, "purchase_cost": asset.purchase_cost,
                    "currency": asset.currency, "profile": json.loads(asset.profile_json or "{}"),
                    "market_value": valuation.market_value if valuation else None,
                    "market_value_low": valuation.market_value_low if valuation else None,
                    "market_value_high": valuation.market_value_high if valuation else None,
                    "liquidation_value": valuation.liquidation_value if valuation else None,
                    "quick_sale_value": valuation.quick_sale_value if valuation else None,
                    "valuation_status": status,
                    "confidence_grade": valuation.confidence_grade if valuation else "D",
                    "source_count": valuation.source_count if valuation else 0,
                    "valuation_sources": json.loads(valuation.valuation_sources or "[]") if valuation else [],
                    "valuation_as_of": valuation.valuation_as_of if valuation else None,
                    "manual_override": bool(valuation and valuation.manual_override),
                    "manual_override_reason": valuation.manual_override_reason if valuation else "",
                })
            return result

    def import_chadong_v21_profile(self, scope="personal"):
        """Explicitly import the user-provided V2.1 profile; never called by migration."""
        with self.db.session() as session:
            existing = session.scalar(select(FixedAsset.id).join(Person).where(
                Person.scope == scope, FixedAsset.name == "茶东新村住宅",
                FixedAsset.asset_type == "REAL_ESTATE", FixedAsset.status == "ACTIVE"))
        if existing:
            return existing
        asset_id = self.add_asset("茶东新村住宅", "REAL_ESTATE", scope=scope,
            asset_subtype="住宅", profile={
                "city": "宜兴", "community": "茶东新村", "area_sqm": "140",
                "floor": "4", "total_floors": "6", "layout": "3室2厅1卫",
                "orientation": "南北通透", "south_view": "无遮挡",
                "renovation": "老装修", "built_year": "1997",
                "garage_area_sqm": "10", "garage_independent_title": False,
                "garage_component_type": "ATTACHED_USE_RIGHT", "garage_liquidity": "LOW",
            })
        self.record_valuation(asset_id, "2026-09-01", Decimal("840000"),
            low=Decimal("780000"), high=Decimal("900000"),
            liquidation_value=Decimal("825000"), quick_sale_value=Decimal("750000"),
            status="MARKET_ESTIMATED", confidence="B-",
            sources=["USER_CONFIRMED_PROFILE", "V2.1_INITIAL_ANCHOR"])
        return asset_id

    def record_purchase(self, asset_id, account_id, occurred_at, amount, *,
                        transaction_cost=0, scope="personal", memo=""):
        """Move verified cash into a fixed asset; only costs become expense."""
        from src.services.fund_flow import UnifiedLedger
        amount = decimal_value(amount, nonnegative=True)
        cost = decimal_value(transaction_cost, nonnegative=True) or Decimal(0)
        if amount is None or amount <= 0:
            raise ValueError("固定资产买入金额必须大于零")
        day = str(occurred_at)[:10]
        with self.db.atomic():
            with self.db.session() as session:
                asset = session.get(FixedAsset, asset_id)
                account = session.get(Account, account_id)
                owner = session.get(Person, asset.owner_id) if asset else None
                if not asset or asset.status != "ACTIVE" or not account or not owner or owner.scope != scope or account.owner_id != owner.id:
                    raise ValueError("固定资产与付款账户不属于当前账套的同一经济所有人")
                if asset.currency != account.currency:
                    raise ValueError("固定资产与付款账户币种不一致")
                snapshot = session.scalar(select(Snapshot).where(
                    Snapshot.account_id == account_id, Snapshot.verification_status == "VERIFIED",
                    Snapshot.captured_at <= day).order_by(Snapshot.captured_at.desc(), Snapshot.id.desc()))
                if snapshot and (snapshot.total_asset < amount + cost or
                                 (snapshot.cash is not None and snapshot.cash < amount + cost)):
                    raise ValueError("核验现金余额不足，不能记录固定资产买入")
                currency = asset.currency
            ledger = UnifiedLedger(self.db)
            total = amount + cost
            transaction_id = ledger._event(scope, "FIXED_ASSET_PURCHASE", total, currency,
                occurred_at, memo=memo)
            lines = [(f"ASSET:fixed:{asset_id}", amount, 0)]
            if cost:
                lines.append(("EXPENSE:fixed-asset-transaction-cost", cost, 0))
            lines.append((f"ASSET:account:{account_id}", 0, total))
            ledger.ledger.post_lines(transaction_id, lines, confirmed=True)
            purchase_valuation_id = self.record_valuation(
                asset_id, day, amount, status="VERIFIED", confidence="A",
                sources=["VERIFIED_TRANSACTION_PRICE"])
            ledger._relation(transaction_id, "FIXED_ASSET_PURCHASE", total, currency,
                from_account_id=account_id, metadata_json=_json({"fixed_asset_id": asset_id,
                    "asset_amount": str(amount), "transaction_cost": str(cost),
                    "valuation_id": purchase_valuation_id}))
            if snapshot:
                with self.db.session() as session:
                    session.add(Snapshot(account_id=account_id, captured_at=day,
                        source="LEDGER_FIXED_ASSET_PURCHASE", verification_status="VERIFIED",
                        total_asset=snapshot.total_asset-total,
                        cash=snapshot.cash-total if snapshot.cash is not None else None,
                        daily_pnl=snapshot.daily_pnl, cumulative_pnl=snapshot.cumulative_pnl,
                        holdings_complete=snapshot.holdings_complete))
            return transaction_id

    def record_verified_revaluation(self, asset_id, as_of, market_value, *, reason,
                                    occurred_at, scope="personal"):
        """Post a user-locked revaluation to ASSET/EQUITY, never income or return."""
        from src.services.fund_flow import UnifiedLedger
        with self.db.atomic():
            with self.db.session() as session:
                asset = session.get(FixedAsset, asset_id)
                owner = session.get(Person, asset.owner_id) if asset else None
                previous = self._latest(session, asset_id, as_of)
                if not asset or asset.status != "ACTIVE" or not owner or owner.scope != scope or not previous:
                    raise ValueError("固定资产、所有权或原估值证据不完整")
                before = previous.market_value
                currency = asset.currency
            value = decimal_value(market_value, nonnegative=True)
            if value is None:
                raise ValueError("估值不能为空")
            valuation_id = self.record_valuation(asset_id, as_of, value, status="VERIFIED",
                confidence="A", sources=["MANUAL_LOCK"], manual_override=True,
                manual_override_reason=reason)
            change = value - before
            if change == 0:
                return {"valuation_id": valuation_id, "transaction_id": None}
            ledger = UnifiedLedger(self.db)
            event_type = "ASSET_REVALUATION_GAIN" if change > 0 else "ASSET_REVALUATION_LOSS"
            event_amount = abs(change)
            transaction_id = ledger._event(scope, event_type, event_amount, currency,
                occurred_at, memo=reason)
            if change > 0:
                lines = [(f"ASSET:fixed:{asset_id}", event_amount, 0),
                         (f"EQUITY:asset-revaluation:{asset_id}", 0, event_amount)]
            else:
                lines = [(f"EQUITY:asset-revaluation:{asset_id}", event_amount, 0),
                         (f"ASSET:fixed:{asset_id}", 0, event_amount)]
            ledger.ledger.post_lines(transaction_id, lines, confirmed=True)
            ledger._relation(transaction_id, "ASSET_REVALUATION", event_amount, currency,
                metadata_json=_json({"fixed_asset_id": asset_id, "valuation_id": valuation_id}))
            return {"valuation_id": valuation_id, "transaction_id": transaction_id}

    def record_sale(self, asset_id, receiving_account_id, occurred_at, sale_price, *,
                    scope="personal", memo="", recorded_at=None):
        """Dispose at a verified transaction price and separate gain/loss from income."""
        from src.services.fund_flow import UnifiedLedger
        # Knowledge is when this disposal is confirmed, not the economic sale
        # instant.  The optional explicit value enables deterministic imports;
        # an interactive confirmation records the current UTC instant once.
        recorded = _aware(recorded_at or now()).isoformat()
        proceeds = decimal_value(sale_price, nonnegative=True)
        if proceeds is None:
            raise ValueError("出售价格不能为空")
        day = str(occurred_at)[:10]
        with self.db.atomic():
            with self.db.session() as session:
                asset = session.get(FixedAsset, asset_id)
                account = session.get(Account, receiving_account_id)
                owner = session.get(Person, asset.owner_id) if asset else None
                previous = self._latest(session, asset_id, day)
                if not asset or asset.status != "ACTIVE" or not account or not owner or owner.scope != scope or account.owner_id != owner.id or not previous:
                    raise ValueError("出售资产、估值或收款账户证据不完整")
                if asset.currency != account.currency:
                    raise ValueError("出售资产与收款账户币种不一致")
                snapshot = session.scalar(select(Snapshot).where(
                    Snapshot.account_id == receiving_account_id,
                    Snapshot.verification_status == "VERIFIED",
                    Snapshot.captured_at <= day).order_by(Snapshot.captured_at.desc(), Snapshot.id.desc()))
                carrying = previous.market_value
                currency = asset.currency
            difference = proceeds - carrying
            event_type = "FIXED_ASSET_DISPOSAL_GAIN" if difference >= 0 else "FIXED_ASSET_DISPOSAL_LOSS"
            total = max(proceeds, carrying)
            ledger = UnifiedLedger(self.db)
            transaction_id = ledger._event(scope, event_type, total, currency, occurred_at,
                                           memo=memo, recorded_at=recorded)
            lines = [(f"ASSET:account:{receiving_account_id}", proceeds, 0)]
            if difference < 0:
                lines.append((f"EQUITY:asset-disposal:{asset_id}", -difference, 0))
            lines.append((f"ASSET:fixed:{asset_id}", 0, carrying))
            if difference > 0:
                lines.append((f"EQUITY:asset-disposal:{asset_id}", 0, difference))
            ledger.ledger.post_lines(transaction_id, lines, confirmed=True,
                                     recorded_at=recorded)
            sale_valuation_id = self.record_valuation(
                asset_id, day, proceeds, status="VERIFIED", confidence="A",
                sources=["VERIFIED_TRANSACTION_PRICE"])
            ledger._relation(transaction_id, "FIXED_ASSET_DISPOSAL", total, currency,
                to_account_id=receiving_account_id, metadata_json=_json({
                    "fixed_asset_id": asset_id, "sale_price": str(proceeds),
                    "carrying_value": str(carrying), "gain_loss": str(difference),
                    "sale_valuation_id": sale_valuation_id}))
            with self.db.session() as session:
                asset = session.get(FixedAsset, asset_id)
                asset.status = "SOLD"
                if snapshot:
                    session.add(Snapshot(account_id=receiving_account_id, captured_at=day,
                        source="LEDGER_FIXED_ASSET_DISPOSAL", verification_status="VERIFIED",
                        total_asset=snapshot.total_asset+proceeds,
                        cash=snapshot.cash+proceeds if snapshot.cash is not None else None,
                        daily_pnl=snapshot.daily_pnl, cumulative_pnl=snapshot.cumulative_pnl,
                        holdings_complete=snapshot.holdings_complete))
                session.add(AuditLog(action="SELL_FIXED_ASSET", payload=_json({
                    "asset_id": asset_id, "transaction_id": transaction_id})))
            return transaction_id
