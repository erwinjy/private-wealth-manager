"""S11 read models over frozen evidence, valuation and decision records.

No method computes Financial Truth or posts an economic event. Incomplete
performance, lot basis, corporate-action linkage and tax evidence remain
explicit gaps. Every collection read has a SQL-level keyset and limit.
"""
from __future__ import annotations

from datetime import date, datetime, time, timezone
from decimal import Decimal
import hashlib
import json

from sqlalchemy import and_, or_, select

from src.application.services.s04_services import (
    S04ApplicationService, _day_cutoff, _knowledge_cutoff, _scope,
)
from src.investment.analysis import (
    benchmark_difference, fixed_income_sensitivity, period_returns, pnl,
)
from src.external_data.gateway import ExternalDataGateway
from src.models.entities import (
    Account, CanonicalTransaction, DecisionEvent, DecisionRecord,
    FundFlowRelation, Instrument, MarketEvidence, Person, PortfolioValuation,
    Position, PositionSnapshot, Snapshot,
)


def _page(limit: int, cursor: int) -> None:
    if type(limit) is not int or type(cursor) is not int or not 1 <= limit <= 200 or cursor < 0:
        raise ValueError("limit 1..200 and nonnegative keyset cursor required")


def _day(value: str) -> str:
    return date.fromisoformat(str(value)[:10]).isoformat()


def _digest(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _valuation_instant(value: str) -> str:
    """Date-only legacy valuations are midnight UTC; full instants stay intact."""
    return _day(value) + "T00:00:00+00:00" if len(value) == 10 else _day_cutoff(value)


class S11ApplicationService:
    def __init__(self, db, *, external_gateway=None):
        self.db = db
        self.core = S04ApplicationService(db)
        self.external_gateway = external_gateway or ExternalDataGateway()

    def portfolio_returns(self, *, scope: str, economic_as_of: str,
                          knowledge_as_of: str | None = None,
                          limit: int = 100, cursor: int = 0) -> dict:
        scope = _scope(scope)
        _page(limit, cursor)
        cutoff = _day_cutoff(economic_as_of)
        day = cutoff[:10]
        known = _knowledge_cutoff(knowledge_as_of) if knowledge_as_of else None
        with self.db.session() as session:
            query = select(PortfolioValuation).where(
                PortfolioValuation.scope == scope,
                PortfolioValuation.as_of <= cutoff,
                PortfolioValuation.id > cursor,
            )
            if known:
                query = query.where(PortfolioValuation.created_at <= known)
            rows = list(session.scalars(query.order_by(PortfolioValuation.id).limit(limit + 1)))
            # Calculation is independent of the presentation page.  Never
            # materialize an unbounded lifetime or silently calculate a return
            # from only the rows that happened to fit this page.
            history_query = select(PortfolioValuation).where(
                PortfolioValuation.scope == scope,
                PortfolioValuation.as_of <= cutoff,
            )
            if known:
                history_query = history_query.where(PortfolioValuation.created_at <= known)
            history = list(session.scalars(history_query.order_by(
                PortfolioValuation.as_of.desc(), PortfolioValuation.id.desc()).limit(201)))
        next_cursor = rows[limit - 1].id if len(rows) > limit else None
        visible = rows[:limit]
        items = [{"id": row.id, "as_of": row.as_of,
                  "total": str(row.total) if row.total is not None else None,
                  "status": row.status, "created_at": row.created_at,
                  "method_version": row.method_version} for row in visible]
        periods = []
        sorted_rows = list(reversed(history))
        if len(history) > 200:
            calculation = {"status": "PARTIAL", "twr": None, "mwr": None,
                           "periods": [], "reason": "VALUATION_WINDOW_LIMIT"}
            return {"scope": scope, "economic_as_of": economic_as_of,
                    "knowledge_as_of": knowledge_as_of,
                    "truth_mode": "HISTORICAL_KNOWLEDGE_TRUTH" if known else "RESTATED_ECONOMIC_TRUTH",
                    "items": items, "next_cursor": next_cursor,
                    "calculation": calculation, "accounting_authority": False}
        if len({row.currency for row in sorted_rows}) > 1:
            calculation = {"status": "INSUFFICIENT_EVIDENCE", "twr": None,
                           "mwr": None, "periods": [], "reason": "MIXED_VALUATION_CURRENCY"}
            return {"scope": scope, "economic_as_of": economic_as_of,
                    "knowledge_as_of": knowledge_as_of,
                    "truth_mode": "HISTORICAL_KNOWLEDGE_TRUTH" if known else "RESTATED_ECONOMIC_TRUTH",
                    "items": items, "next_cursor": next_cursor,
                    "calculation": calculation, "accounting_authority": False}
        if len({row.method_version for row in sorted_rows}) > 1:
            calculation = {"status": "INSUFFICIENT_EVIDENCE", "twr": None,
                           "mwr": None, "periods": [], "reason": "MIXED_VALUATION_METHOD"}
            return {"scope": scope, "economic_as_of": economic_as_of,
                    "knowledge_as_of": knowledge_as_of,
                    "truth_mode": "HISTORICAL_KNOWLEDGE_TRUTH" if known else "RESTATED_ECONOMIC_TRUTH",
                    "items": items, "next_cursor": next_cursor,
                    "calculation": calculation, "accounting_authority": False}
        for older, newer in zip(sorted_rows, sorted_rows[1:]):
            if _valuation_instant(older.as_of) >= _valuation_instant(newer.as_of):
                break
            try:
                components = json.loads(newer.components_json)
            except (TypeError, ValueError):
                break
            if (older.total is None or newer.total is None or
                not isinstance(components, dict) or
                components.get("flow_complete") is not True or
                components.get("external_flow") is None or
                not components.get("source_id")):
                break
            periods.append({"start_at": _valuation_instant(older.as_of),
                            "end_at": _valuation_instant(newer.as_of),
                            "recorded_at": newer.created_at,
                            "opening_value": older.total, "closing_value": newer.total,
                            "external_flow": components["external_flow"],
                            "external_flow_at": components.get("external_flow_at", _valuation_instant(newer.as_of)),
                            "source_id": components["source_id"],
                            "quality": (
                                "VERIFIED" if older.status in {"VERIFIED", "VERIFIED_STATEMENT"}
                                and newer.status in {"VERIFIED", "VERIFIED_STATEMENT"}
                                else "ESTIMATED" if older.status in {"VERIFIED", "VERIFIED_STATEMENT", "ESTIMATED"}
                                and newer.status in {"VERIFIED", "VERIFIED_STATEMENT", "ESTIMATED"}
                                else "PARTIAL")})
        if len(periods) != max(0, len(sorted_rows) - 1):
            calculation = {"status": "INSUFFICIENT_EVIDENCE", "twr": None,
                           "mwr": None, "periods": [], "reason": "FLOW_OR_SOURCE_GAP"}
        else:
            try:
                calculation = period_returns(periods, economic_as_of=cutoff,
                                             knowledge_as_of=known)
            except ValueError:
                calculation = {"status": "REVIEW_REQUIRED", "twr": None,
                               "mwr": None, "periods": [], "reason": "VALUATION_CONTRADICTION"}
        if (sorted_rows and sorted_rows[-1].as_of[:10] < day and
                calculation["status"] != "REVIEW_REQUIRED"):
            calculation["status"] = "STALE"
            calculation["reason"] = "NO_SAME_DAY_VALUATION"
        return {"scope": scope, "economic_as_of": economic_as_of,
                "knowledge_as_of": knowledge_as_of,
                "truth_mode": "HISTORICAL_KNOWLEDGE_TRUTH" if known else "RESTATED_ECONOMIC_TRUTH",
                "items": items, "next_cursor": next_cursor,
                "calculation": calculation, "accounting_authority": False}

    def positions(self, *, scope: str, economic_as_of: str,
                  knowledge_as_of: str | None = None,
                  limit: int = 100, cursor: int = 0) -> dict:
        scope = _scope(scope)
        _page(limit, cursor)
        cutoff = _day_cutoff(economic_as_of)
        known = _knowledge_cutoff(knowledge_as_of) if knowledge_as_of else None
        day = cutoff[:10]
        start = day + "T00:00:00+00:00"
        with self.db.session() as session:
            query = (select(PositionSnapshot, Snapshot, Position, Instrument)
                     .join(Snapshot, PositionSnapshot.snapshot_id == Snapshot.id)
                     .join(Account, Snapshot.account_id == Account.id)
                     .join(Person, Account.owner_id == Person.id)
                     .join(Instrument, PositionSnapshot.instrument_id == Instrument.id)
                     .join(Position, and_(Position.account_id == Account.id,
                                          Position.instrument_id == Instrument.id))
                     .where(Person.scope == scope, Snapshot.captured_at >= start,
                            Snapshot.captured_at <= cutoff,
                            PositionSnapshot.id > cursor))
            if known:
                query = query.where(Snapshot.created_at <= known,
                                    Position.updated_at <= known)
            rows = session.execute(query.order_by(PositionSnapshot.id).limit(limit + 1)).all()
        next_cursor = rows[limit - 1][0].id if len(rows) > limit else None
        items = []
        for position_snapshot, snapshot, position, instrument in rows[:limit]:
            # Current position basis is not retroactively valid at a prior
            # cutoff. Even when computable, basis provenance is incomplete.
            basis_current = position.updated_at <= cutoff
            result = pnl(market_value=position_snapshot.market_value,
                         cost_basis=position.cost_basis if basis_current else None,
                         source_ids=[f"position:{position.id}",
                                     f"snapshot:{snapshot.id}"],
                         quality="REVIEW_REQUIRED")
            items.append({"position_id": position.id,
                          "instrument_id": instrument.id, "instrument_name": instrument.name,
                          "snapshot_id": snapshot.id,
                          "as_of": snapshot.captured_at,
                          "market_value": str(position_snapshot.market_value)
                          if position_snapshot.market_value is not None else None,
                          "cost_basis": str(position.cost_basis)
                          if basis_current and position.cost_basis is not None else None,
                          "realized_pnl": None, "unrealized_pnl": result["unrealized"],
                          "status": result["status"],
                          "provenance": {"snapshot_source": snapshot.source,
                                         "snapshot_status": snapshot.verification_status,
                                         "position_id": position.id}})
        return {"scope": scope, "economic_as_of": economic_as_of,
                "knowledge_as_of": knowledge_as_of, "items": items,
                "next_cursor": next_cursor, "accounting_authority": False}

    def lifecycle(self, *, scope: str, economic_as_of: str,
                  knowledge_as_of: str | None = None,
                  limit: int = 100, cursor: int = 0) -> dict:
        scope = _scope(scope)
        _page(limit, cursor)
        cutoff = _day_cutoff(economic_as_of)
        known = _knowledge_cutoff(knowledge_as_of) if knowledge_as_of else None
        with self.db.session() as session:
            query = (select(FundFlowRelation, CanonicalTransaction)
                     .join(CanonicalTransaction,
                           FundFlowRelation.transaction_id == CanonicalTransaction.id)
                     .where(CanonicalTransaction.scope == scope,
                            CanonicalTransaction.effective_at <= cutoff,
                            FundFlowRelation.id > cursor,
                            FundFlowRelation.relation_type.in_(
                                ("INVESTMENT_BUY", "INVESTMENT_SELL",
                                 "INVESTMENT_DEPOSIT", "INVESTMENT_WITHDRAWAL"))))
            if known:
                query = query.where(CanonicalTransaction.recorded_at <= known,
                                    FundFlowRelation.created_at <= known)
            rows = session.execute(query.order_by(FundFlowRelation.id).limit(limit + 1)).all()
        next_cursor = rows[limit - 1][0].id if len(rows) > limit else None
        action = {"INVESTMENT_BUY": "ADD", "INVESTMENT_SELL": "REDUCE",
                  "INVESTMENT_DEPOSIT": "ENTER_CANDIDATE",
                  "INVESTMENT_WITHDRAWAL": "EXIT_CANDIDATE"}
        items = [{"relation_id": relation.id,
                  "transaction_id": transaction.id,
                  "action": action[relation.relation_type] if transaction.status in {"CONFIRMED", "VERIFIED"} else "REVIEW",
                  "amount": str(relation.amount), "currency": relation.currency,
                  "effective_at": transaction.effective_at,
                  "recorded_at": transaction.recorded_at,
                  "status": "REVIEW_REQUIRED" if relation.confidence < Decimal("1")
                  or relation.status != "VERIFIED" or transaction.status not in {"CONFIRMED", "VERIFIED"} else "EVIDENCE_ONLY",
                  "source_identity": transaction.identity,
                  "accounting_authority": False}
                 for relation, transaction in rows[:limit]]
        return {"scope": scope, "economic_as_of": economic_as_of,
                "knowledge_as_of": knowledge_as_of, "items": items,
                "next_cursor": next_cursor}

    def corporate_actions(self, *, symbol: str, economic_as_of: str,
                          knowledge_as_of: str | None = None,
                          limit: int = 100, cursor: int = 0) -> dict:
        _page(limit, cursor)
        if not symbol.strip() or len(symbol) > 128:
            raise ValueError("nonblank symbol required")
        cutoff = _day_cutoff(economic_as_of)
        known = _knowledge_cutoff(knowledge_as_of) if knowledge_as_of else None
        page = self.external_gateway.query(family="market.corporate_actions", key=symbol,
            economic_as_of=cutoff, knowledge_as_of=known, limit=limit, cursor=cursor)
        return {"symbol": symbol, "provider_status": page["status"], "items": [{
            "evidence_id": row["fact_id"], "source": row["source_id"],
            "observed_at": row["observed_at"], "retrieved_at": row["recorded_at"],
            "digest": row["content_digest"], "quality": row["quality"],
            "action_type": row["unit"] if row["unit"] in {"SPLIT_RATIO", "DIVIDEND_PER_SHARE"} else "UNKNOWN",
            "ratio_or_amount": str(row["value"]) if row["value"] is not None else None,
            "effective_at": row["effective_at"], "recorded_at": row["recorded_at"],
            "entitlement_status": "INSUFFICIENT_HOLDER_EVIDENCE",
            "status": "REVIEW_REQUIRED", "ledger_effect": None,
        } for row in page["items"]], "next_cursor": page["next_cursor"],
            "accounting_authority": False}

    def household_report(self, *, scope: str, economic_as_of: str,
                         knowledge_as_of: str | None = None) -> dict:
        scope = _scope(scope)
        truth = self.core.financial_truth(scope=scope, economic_as_of=economic_as_of,
                                          knowledge_as_of=knowledge_as_of)
        return {"scope": scope, "economic_as_of": economic_as_of,
                "knowledge_as_of": knowledge_as_of,
                "net_worth": truth.get("value"),
                "status": truth.get("status"), "quality": truth.get("quality"),
                "contradictions": truth.get("contradictions"),
                "provenance": truth.get("provenance"),
                "performance": self.portfolio_returns(
                    scope=scope, economic_as_of=economic_as_of,
                    knowledge_as_of=knowledge_as_of, limit=2)["calculation"],
                "tax_liability": None, "tax_status": "INSUFFICIENT_EVIDENCE",
                "investment_positions": self.positions(scope=scope,economic_as_of=economic_as_of,
                    knowledge_as_of=knowledge_as_of,limit=100),
                "investment_lifecycle": self.lifecycle(scope=scope,economic_as_of=economic_as_of,
                    knowledge_as_of=knowledge_as_of,limit=100),
                "benchmark_status": "INSUFFICIENT_EVIDENCE_NO_SELECTED_PERIOD"}

    def fixed_income_evidence(self, *, scope: str, position_snapshot_id: int,
                              symbol: str, yield_change: str, economic_as_of: str,
                              knowledge_as_of: str | None = None) -> dict:
        scope = _scope(scope)
        cutoff = _day_cutoff(economic_as_of)
        known = _knowledge_cutoff(knowledge_as_of) if knowledge_as_of else None
        with self.db.session() as session:
            query = select(PositionSnapshot, Snapshot, Instrument).join(Snapshot,
                PositionSnapshot.snapshot_id == Snapshot.id).join(Account, Snapshot.account_id == Account.id)
            query = query.join(Person, Account.owner_id == Person.id).join(Instrument,
                PositionSnapshot.instrument_id == Instrument.id).where(Person.scope == scope,
                    PositionSnapshot.id == position_snapshot_id, Snapshot.captured_at <= cutoff,
                    Instrument.code == symbol)
            if known:
                query = query.where(Snapshot.created_at <= known)
            row = session.execute(query.limit(1)).first()
        if row is None:
            raise LookupError("owned position evidence unavailable")
        position, snapshot, instrument = row
        from src.investment.analysis import money
        try:
            child_verified = money(position.confidence,"confidence") == Decimal("1")
        except ValueError:
            child_verified = False
        page = self.external_gateway.query(family="market.fixed_income", key=symbol,
            economic_as_of=cutoff, knowledge_as_of=known, limit=200)
        duration = next((f for f in page["items"] if f["unit"] == "MODIFIED_DURATION"
                         and f["freshness"] == "CURRENT" and f["value"] is not None
                         and f["quality"] in {"ESTIMATED", "VERIFIED", "OFFICIAL"}
                         and f["confidence"] > Decimal("0")), None)
        if (duration is None or page["next_cursor"] is not None or position.market_value is None or
            snapshot.captured_at[:10] != cutoff[:10] or instrument.type != "BOND" or
            snapshot.verification_status not in {"VERIFIED", "VERIFIED_STATEMENT"} or not child_verified):
            return {"scope": scope, "first_order_price_change": None, "status": "INSUFFICIENT_EVIDENCE",
                "method": "FIRST_ORDER_DURATION_ONLY", "source_ids": [f"snapshot:{snapshot.id}"],
                "source_validation": "DATED_INSTRUMENT_RISK_EVIDENCE_GAP", "accounting_authority": False}
        result = fixed_income_sensitivity(market_value=position.market_value,
            modified_duration=duration["value"], yield_change=yield_change,
            source_ids=[f"snapshot:{snapshot.id}", duration["fact_id"]])
        return {"scope": scope, **result, "source_validation": "STORED_POSITION_S08_RISK_EVIDENCE"}

    def decision(self, *, scope: str, decision_id: int,
                 economic_as_of: str | None = None,
                 knowledge_as_of: str | None = None,
                 limit: int = 100, cursor: int = 0) -> dict:
        scope = _scope(scope)
        _page(limit, cursor)
        if type(decision_id) is not int or decision_id <= 0:
            raise ValueError("positive decision_id required")
        cutoff = _day_cutoff(economic_as_of) if economic_as_of else None
        known = _knowledge_cutoff(knowledge_as_of) if knowledge_as_of else None
        with self.db.session() as session:
            row = session.get(DecisionRecord, decision_id)
            if row is None or _digest(row.payload) != row.digest:
                raise LookupError("decision unavailable")
            if (cutoff and _day_cutoff(row.as_of) > cutoff) or (known and row.created_at > known):
                raise LookupError("decision unavailable")
            try:
                body = json.loads(row.payload)
            except ValueError as exc:
                raise LookupError("decision unavailable") from exc
            if not isinstance(body, dict):
                raise LookupError("decision unavailable")
            context = body.get("context")
            declared_scope = body.get("scope") or (
                context.get("scope") if isinstance(context, dict) else None)
            if declared_scope != scope:
                raise LookupError("decision unavailable")
            query = select(DecisionEvent).where(
                DecisionEvent.decision_id == decision_id, DecisionEvent.id > cursor)
            if known:
                query = query.where(DecisionEvent.created_at <= known)
            events = list(session.scalars(query.order_by(DecisionEvent.id).limit(limit + 1)))
        visible_events = events[:limit]
        eligible = []
        for event in visible_events:
            try:
                payload = json.loads(event.payload)
                if not isinstance(payload, dict):
                    continue
                effective = payload.get("effective_at") or payload.get("as_of") or payload.get("scheduled_at")
                if cutoff and (not effective or _day_cutoff(effective) > cutoff):
                    continue
                if known and payload.get("recorded_at") and _knowledge_cutoff(payload["recorded_at"]) > known:
                    continue
            except (TypeError, ValueError):
                continue
            eligible.append((event, payload))
        return {"decision_id": decision_id, "scope": scope,
                "economic_as_of": economic_as_of, "knowledge_as_of": knowledge_as_of,
                "model_suggestion": body.get("proposal"),
                "user_decision": [payload for event, payload in eligible
                                  if event.kind == "USER_FEEDBACK"],
                "later_outcome": [payload for event, payload in eligible
                                  if event.kind == "OUTCOME_REVIEW"],
                "next_cursor": visible_events[-1].id if len(events) > limit else None,
                "status": "PARTIAL" if len(events) > limit else "EVIDENCE_ONLY",
                "accounting_authority": False}

    def fixed_income_analysis(self, *, scope: str, market_value: str,
                              modified_duration: str, yield_change: str,
                              source_ids: list[str]) -> dict:
        result = fixed_income_sensitivity(
            market_value=market_value, modified_duration=modified_duration,
            yield_change=yield_change, source_ids=source_ids)
        return {"scope": _scope(scope), **result,
                "source_validation": "UNVERIFIED_CLIENT_REFERENCE"}

    def benchmark_analysis(self, *, scope: str, portfolio_return: str,
                           benchmark_start: str, benchmark_end: str,
                           source_ids: list[str], start_at: str | None = None,
                           end_at: str | None = None, recorded_at: str | None = None,
                           economic_as_of: str | None = None,
                           knowledge_as_of: str | None = None) -> dict:
        scope = _scope(scope)
        if not all((start_at, end_at, recorded_at, economic_as_of)) or len(set(source_ids)) < 2:
            return {"scope": scope, "benchmark_return": None, "active_return": None,
                    "status": "INSUFFICIENT_EVIDENCE", "source_ids": source_ids,
                    "source_validation": "MATCHING_DATED_PERIOD_REQUIRED",
                    "accounting_authority": False, "economic_as_of": economic_as_of,
                    "knowledge_as_of": knowledge_as_of}
        from src.investment.analysis import instant
        if instant(start_at) >= instant(end_at) or instant(end_at) > instant(_day_cutoff(economic_as_of)):
            raise ValueError("benchmark period violates economic cutoff")
        if knowledge_as_of and instant(recorded_at) > instant(_knowledge_cutoff(knowledge_as_of)):
            raise ValueError("benchmark violates knowledge cutoff")
        result = benchmark_difference(
            portfolio_return=portfolio_return, benchmark_start=benchmark_start,
            benchmark_end=benchmark_end, source_ids=source_ids,
            source_quality="UNVERIFIED_CLIENT_REFERENCE")
        return {"scope": scope, **result,
                "source_validation": "UNVERIFIED_CLIENT_REFERENCE",
                "start_at": start_at, "end_at": end_at,
                "recorded_at": recorded_at, "economic_as_of": economic_as_of,
                "knowledge_as_of": knowledge_as_of}

    def tax_facts(self, *, scope: str, proceeds: str,
                  cost_basis: str | None, source_ids: list[str]) -> dict:
        result = pnl(proceeds=proceeds, cost_basis=cost_basis,
                     source_ids=source_ids, quality="REVIEW_REQUIRED")
        return {"scope": _scope(scope), **result,
                "source_validation": "UNVERIFIED_CLIENT_REFERENCE"}
