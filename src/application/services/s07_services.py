"""S07 application boundary over the existing schema-14 financial core."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import json
import re
from typing import Any

from sqlalchemy import and_, cast, exists, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB

from src.api.errors import not_found, review_required, validation
from src.application.services.s04_services import _scope
from src.models.entities import (
    AuditLog, CanonicalTransaction, FundFlowRelation, Setting, TransactionSource,
)
from src.services.general_ledger import GeneralLedger, canonical_json
from src.services.s07.reconciliation import CanonicalRecord, ReconciliationEngine, SourceRecord
from src.services.transaction_pipeline import TransactionPipeline

MAX_PAGE_SIZE = 200
RECURRING_STATES = {"CONFIRMED", "IGNORED"}


def _aware(value: str, field: str) -> str:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise validation(f"{field} must be an ISO-8601 timestamp with timezone") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise validation(f"{field} must include an explicit timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def _page(limit: int, cursor: int | None) -> tuple[int, int]:
    if not isinstance(limit, int) or limit < 1 or limit > MAX_PAGE_SIZE:
        raise validation(f"limit must be between 1 and {MAX_PAGE_SIZE}")
    cursor_id = int(cursor or 0)
    if cursor_id < 0:
        raise validation("cursor must be a non-negative integer")
    return limit, cursor_id


class S07ApplicationService:
    """Bounded queries and governed commands; never a second ledger."""

    def __init__(self, db):
        self.db = db
        self.pipeline = TransactionPipeline(db)
        self.ledger = GeneralLedger(db)
        self.reconciliation_engine = ReconciliationEngine()

    def ingestion_inbox(self, *, scope: str, limit: int = 100,
                        cursor: int | None = None) -> dict[str, Any]:
        scope = _scope(scope)
        limit, cursor_id = _page(limit, cursor)
        with self.db.session() as session:
            rows = session.execute(
                select(TransactionSource, CanonicalTransaction)
                .outerjoin(CanonicalTransaction,
                           CanonicalTransaction.id == TransactionSource.transaction_id)
                .where(TransactionSource.scope == scope,
                       TransactionSource.id > cursor_id)
                .order_by(TransactionSource.id)
                .limit(limit + 1)
            ).all()
        page_rows = rows[:limit]
        items = []
        for source, transaction in page_rows:
            items.append({
                "source_id": source.id,
                "provider": source.provider,
                "external_id": source.message_id,
                "status": source.status,
                "review_state": ("ACCEPTED" if source.status == "LINKED"
                                 else "REVIEW_REQUIRED"),
                "received_at": source.received_at,
                "payload_hash": source.payload_hash,
                "canonical_transaction_id": source.transaction_id,
                "economic_identity": transaction.identity if transaction else None,
                "effective_at": transaction.effective_at if transaction else None,
            })
        return {
            "items": items,
            "limit": limit,
            "cursor": cursor_id or None,
            "next_cursor": page_rows[-1][0].id if len(rows) > limit and page_rows else None,
        }

    @staticmethod
    def _recurring_setting_key(scope: str, pattern_key: str) -> str:
        return f"s07:recurring:{scope}:{pattern_key}"

    @staticmethod
    def _recurring_history_prefix(scope: str, pattern_key: str) -> str:
        return f"s07:recurring:history:{scope}:{pattern_key}:"

    @staticmethod
    def _source_effective_column(session):
        """Read the UTC economic time from existing normalized source evidence.

        Schema 14 has no separate source-effective column. Its canonical JSON
        stores `occurred_at` in UTC; received_at is knowledge time, not a valid
        economic cutoff. Both supported backends filter before SQL pagination.
        """
        dialect = session.get_bind().dialect.name
        if dialect == "postgresql":
            return cast(TransactionSource.normalized_json, JSONB)["occurred_at"].as_string()
        if dialect == "sqlite":
            return func.json_extract(TransactionSource.normalized_json, "$.occurred_at")
        raise validation("unsupported source evidence SQL dialect")

    def recurring(self, *, scope: str, as_of: str, knowledge_as_of: str | None = None,
                  limit: int = 100, cursor: int | None = None) -> dict[str, Any]:
        scope = _scope(scope)
        cutoff = _aware(as_of, "as_of")
        known = _aware(knowledge_as_of, "knowledge_as_of") if knowledge_as_of else None
        limit, cursor_id = _page(limit, cursor)
        result = self.pipeline.subscription_page(
            scope, cutoff, knowledge_as_of=known, limit=limit, cursor=cursor_id)
        with self.db.session() as session:
            for item in result["items"]:
                pattern_key = item["pattern_key"]
                state = None
                if known is None:
                    setting = session.get(
                        Setting, self._recurring_setting_key(scope, pattern_key))
                    if setting is not None:
                        state = json.loads(setting.value)
                else:
                    prefix = self._recurring_history_prefix(scope, pattern_key)
                    event = session.scalar(
                        select(Setting).where(
                            Setting.key >= prefix,
                            Setting.key <= prefix + known,
                        ).order_by(Setting.key.desc()).limit(1)
                    )
                    if event is not None:
                        state = json.loads(event.value)
                    else:
                        # RC18.1 stored only a latest-state pointer plus append-only
                        # AuditLog rows. Recover the historical state without mutating
                        # that evidence. This fallback is bounded and fails closed.
                        legacy = session.scalars(
                            select(AuditLog).where(
                                AuditLog.action == "S07_RECURRING_STATE",
                                AuditLog.payload.contains(
                                    f'"pattern_key":"{pattern_key}"'),
                            ).order_by(AuditLog.id.desc()).limit(5001)
                        ).all()
                        if len(legacy) > 5000:
                            raise review_required(
                                "recurring state history exceeds bounded audit lookup")
                        candidates = []
                        for row in legacy:
                            prior = json.loads(row.payload)
                            if (prior.get("scope") == scope
                                    and prior.get("pattern_key") == pattern_key
                                    and prior.get("recorded_at", "") <= known):
                                candidates.append((prior["recorded_at"], row.id, prior))
                        if candidates:
                            state = max(candidates)[2]
                if state is not None:
                    item["status"] = state["status"]
                    item["state_recorded_at"] = state["recorded_at"]
        result["as_of"] = cutoff
        result["knowledge_as_of"] = known
        return result

    def set_recurring_state(self, pattern_key: str, *, scope: str, status: str,
                            actor: str, reason: str, recorded_at: str) -> dict[str, Any]:
        scope = _scope(scope)
        if not re.fullmatch(r"[0-9a-f]{64}", str(pattern_key)):
            raise validation("pattern_key must be a 64-character lowercase SHA256")
        status = str(status).upper()
        if status not in RECURRING_STATES:
            raise validation("status must be CONFIRMED or IGNORED")
        actor = str(actor).strip()
        reason = str(reason).strip()
        if not actor or not reason:
            raise validation("actor and reason are required")
        recorded = _aware(recorded_at, "recorded_at")
        key = self._recurring_setting_key(scope, pattern_key)
        event_key = self._recurring_history_prefix(scope, pattern_key) + recorded
        state = {"pattern_key": pattern_key, "scope": scope, "status": status,
                 "actor": actor, "reason": reason, "recorded_at": recorded}
        with self.db.atomic():
            with self.db.session() as session:
                immutable_event = session.get(Setting, event_key)
                if immutable_event is not None:
                    if immutable_event.value != canonical_json(state):
                        raise review_required(
                            "conflicting recurring state at the same recorded timestamp")
                    return state
                session.add(Setting(key=event_key, value=canonical_json(state)))
                setting = session.get(Setting, key)
                if setting is None:
                    session.add(Setting(key=key, value=canonical_json(state)))
                else:
                    previous = json.loads(setting.value)
                    if previous.get("recorded_at", "") <= recorded:
                        setting.value = canonical_json(state)
                session.add(AuditLog(action="S07_RECURRING_STATE",
                                     payload=canonical_json(state)))
        return state

    def reconciliation(self, *, scope: str, account_id: int | None, as_of: str,
                       knowledge_as_of: str | None = None, limit: int = 100,
                       cursor: int | None = None) -> dict[str, Any]:
        """Return bounded reconciliation items from both source and canonical sides.

        Cursor space is split in two:
        - [0, CANONICAL_CURSOR_BASE): TransactionSource ids
        - [CANONICAL_CURSOR_BASE, ...): canonical-only ids

        Linked multi-source evidence is expanded for the selected canonical facts so
        wallet + bank corroboration is evaluated as one reconciliation item.
        """
        scope = _scope(scope)
        cutoff = _aware(as_of, "as_of")
        known = _aware(knowledge_as_of, "knowledge_as_of") if knowledge_as_of else None
        limit, cursor_id = _page(limit, cursor)
        CANONICAL_CURSOR_BASE = 1_000_000_000_000
        if cursor_id >= CANONICAL_CURSOR_BASE:
            source_cursor = None
            canonical_cursor = cursor_id - CANONICAL_CURSOR_BASE
        else:
            source_cursor = cursor_id
            canonical_cursor = None

        selected_source_rows: list[tuple[TransactionSource, CanonicalTransaction | None]] = []
        canonical_only_rows: list[CanonicalTransaction] = []
        next_cursor = None

        def _account_filter_for_transaction(transaction_id_column):
            if account_id is None:
                return None
            return exists(select(FundFlowRelation.id).where(
                FundFlowRelation.transaction_id == transaction_id_column,
                or_(FundFlowRelation.from_account_id == account_id,
                    FundFlowRelation.to_account_id == account_id),
            ))

        with self.db.session() as session:
            if source_cursor is not None:
                join_on = CanonicalTransaction.id == TransactionSource.transaction_id
                if known:
                    join_on = and_(join_on, CanonicalTransaction.recorded_at <= known)
                # One SQL aggregate selects the first visible source for each
                # economic position. A per-row correlated MIN() becomes
                # quadratic on the existing Schema-14 source indexes at 200k.
                # Negative source ids give every unlinked row its own group.
                visible_siblings = [TransactionSource.scope == scope]
                if known:
                    visible_siblings.append(TransactionSource.received_at <= known)
                representatives = (
                    select(func.min(TransactionSource.id).label("source_id"))
                    .where(*visible_siblings)
                    .group_by(func.coalesce(
                        TransactionSource.transaction_id, -TransactionSource.id))
                    .subquery()
                )
                # Paginate visible canonical groups and not-yet-canonical source
                # evidence separately. Each SQL branch is bounded to limit+1;
                # merging two small ordered pages preserves global source-id
                # order without an O(N^2) LEFT JOIN against the grouped table.
                # A future canonical must not suppress any D1-known source.
                source_effective = self._source_effective_column(session)
                visible_query = (
                    select(TransactionSource, CanonicalTransaction)
                    .join(CanonicalTransaction, join_on)
                    .where(
                        TransactionSource.scope == scope,
                        TransactionSource.id > source_cursor,
                        TransactionSource.id.in_(
                            select(representatives.c.source_id)),
                        CanonicalTransaction.effective_at <= cutoff,
                    )
                    .order_by(TransactionSource.id)
                    .limit(limit + 1)
                )
                if known:
                    visible_query = visible_query.where(
                        TransactionSource.received_at <= known)
                account_filter = _account_filter_for_transaction(
                    TransactionSource.transaction_id)
                if account_filter is not None:
                    visible_query = visible_query.where(account_filter)
                visible_rows = session.execute(visible_query).all()

                hidden_rows = []
                if account_filter is None:
                    hidden_query = (
                        select(TransactionSource, CanonicalTransaction)
                        .outerjoin(CanonicalTransaction, join_on)
                        .where(
                            TransactionSource.scope == scope,
                            TransactionSource.id > source_cursor,
                            CanonicalTransaction.id.is_(None),
                            source_effective <= cutoff,
                        )
                        .order_by(TransactionSource.id)
                        .limit(limit + 1)
                    )
                    if known:
                        hidden_query = hidden_query.where(
                            TransactionSource.received_at <= known)
                    hidden_rows = session.execute(hidden_query).all()
                raw_sources = sorted(
                    [*visible_rows, *hidden_rows], key=lambda row: row[0].id
                )[:limit + 1]
                selected_source_rows = raw_sources[:limit]

                if len(raw_sources) > limit:
                    next_cursor = selected_source_rows[-1][0].id
                else:
                    # Source side is exhausted. Fill any remaining logical page
                    # capacity with canonical-only facts.
                    remaining = max(0, limit - len(selected_source_rows))
                    no_source = ~exists(select(TransactionSource.id).where(
                        TransactionSource.transaction_id == CanonicalTransaction.id))
                    canonical_query = select(CanonicalTransaction).where(
                        CanonicalTransaction.scope == scope,
                        CanonicalTransaction.id > 0,
                        CanonicalTransaction.effective_at <= cutoff,
                        no_source,
                    )
                    if known:
                        canonical_query = canonical_query.where(
                            CanonicalTransaction.recorded_at <= known)
                    account_filter = _account_filter_for_transaction(
                        CanonicalTransaction.id)
                    if account_filter is not None:
                        canonical_query = canonical_query.where(account_filter)
                    # Even a source-filled page must look ahead one canonical-only
                    # row so a MISSING_IN_SOURCE fact remains reachable.
                    raw_canonicals = session.scalars(
                        canonical_query.order_by(CanonicalTransaction.id)
                        .limit(remaining + 1)
                    ).all()
                    canonical_only_rows = raw_canonicals[:remaining]
                    if len(raw_canonicals) > remaining:
                        next_cursor = (
                            CANONICAL_CURSOR_BASE + canonical_only_rows[-1].id
                            if canonical_only_rows else CANONICAL_CURSOR_BASE
                        )
            else:
                no_source = ~exists(select(TransactionSource.id).where(
                    TransactionSource.transaction_id == CanonicalTransaction.id))
                canonical_query = select(CanonicalTransaction).where(
                    CanonicalTransaction.scope == scope,
                    CanonicalTransaction.id > canonical_cursor,
                    CanonicalTransaction.effective_at <= cutoff,
                    no_source,
                )
                if known:
                    canonical_query = canonical_query.where(
                        CanonicalTransaction.recorded_at <= known)
                account_filter = _account_filter_for_transaction(CanonicalTransaction.id)
                if account_filter is not None:
                    canonical_query = canonical_query.where(account_filter)
                raw_canonicals = session.scalars(
                    canonical_query.order_by(CanonicalTransaction.id)
                    .limit(limit + 1)
                ).all()
                canonical_only_rows = raw_canonicals[:limit]
                if len(raw_canonicals) > limit and canonical_only_rows:
                    next_cursor = CANONICAL_CURSOR_BASE + canonical_only_rows[-1].id

            # Expand all corroborating sources for canonical facts selected on the
            # source side, so one page cannot split wallet/bank evidence and change
            # reconciliation semantics.
            selected_tx_ids = {
                tx.id for _, tx in selected_source_rows if tx is not None
            }
            expanded_by_tx: dict[int, list[TransactionSource]] = {}
            if selected_tx_ids:
                source_query = select(TransactionSource).where(
                    TransactionSource.scope == scope,
                    TransactionSource.transaction_id.in_(selected_tx_ids),
                )
                if known:
                    source_query = source_query.where(TransactionSource.received_at <= known)
                expansion_limit = max(1, limit * 32)
                all_linked = session.scalars(
                    source_query.order_by(TransactionSource.id).limit(
                        expansion_limit + 1
                    )
                ).all()
                if len(all_linked) > expansion_limit:
                    raise review_required(
                        "corroborating source group exceeds bounded expansion limit")
                for source in all_linked:
                    expanded_by_tx.setdefault(source.transaction_id, []).append(source)

        sources: list[SourceRecord] = []
        canonicals: dict[int, CanonicalRecord] = {}

        # Unlinked sources are represented individually; linked facts use the expanded
        # corroborating source set.
        seen_source_ids: set[int] = set()
        for source, transaction in selected_source_rows:
            rows = (
                expanded_by_tx.get(transaction.id, [source])
                if transaction is not None else [source]
            )
            if transaction is not None:
                canonicals.setdefault(transaction.id, CanonicalRecord(
                    canonical_id=transaction.id,
                    identity=transaction.identity,
                    amount=transaction.amount,
                    currency=transaction.currency,
                    effective_at=transaction.effective_at,
                ))
            for current in rows:
                if current.id in seen_source_ids:
                    continue
                seen_source_ids.add(current.id)
                try:
                    normalized = json.loads(current.normalized_json)
                    source_amount = normalized["amount"]
                    source_currency = normalized["currency"]
                    source_effective = normalized["occurred_at"]
                except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                    continue
                identity = (
                    transaction.identity if transaction is not None
                    else f"source:{current.provider}:{current.message_id}"
                )
                sources.append(SourceRecord(
                    source_id=str(current.id),
                    source_identity=f"{current.provider}:{current.message_id}",
                    payload_hash=current.payload_hash,
                    identity=identity,
                    amount=source_amount,
                    currency=source_currency,
                    effective_at=source_effective,
                ))

        for transaction in canonical_only_rows:
            canonicals.setdefault(transaction.id, CanonicalRecord(
                canonical_id=transaction.id,
                identity=transaction.identity,
                amount=transaction.amount,
                currency=transaction.currency,
                effective_at=transaction.effective_at,
            ))

        reconciled = self.reconciliation_engine.reconcile(
            sources, list(canonicals.values()))
        items = []
        for item in reconciled:
            data = asdict(item)
            data["code"] = item.code.value
            data["item_id"] = int(item.source_ids[0]) if item.source_ids else None
            data["requires_review"] = item.code.value != "MATCHED"
            items.append(data)

        return {
            "items": items,
            "limit": limit,
            "cursor": cursor_id or None,
            "next_cursor": next_cursor,
            "scope": scope,
            "account_id": account_id,
            "as_of": cutoff,
            "knowledge_as_of": known,
            "synthetic_balancing_entries": 0,
        }

    def confirm_reconciliation(self, source_id: int, *, scope: str,
                               canonical_transaction_id: int, actor: str,
                               reason: str, recorded_at: str) -> dict[str, Any]:
        scope = _scope(scope)
        actor = str(actor).strip()
        reason = str(reason).strip()
        recorded = _aware(recorded_at, "recorded_at")
        if not actor or not reason:
            raise validation("actor and reason are required")
        with self.db.session() as session:
            source = session.scalar(select(TransactionSource).where(
                TransactionSource.id == int(source_id),
                TransactionSource.scope == scope))
            transaction = session.scalar(select(CanonicalTransaction).where(
                CanonicalTransaction.id == int(canonical_transaction_id),
                CanonicalTransaction.scope == scope))
            if source is None or transaction is None:
                raise not_found("reconciliation target not found")
            if source.transaction_id == transaction.id and source.status == "LINKED":
                return {"status": "CONFIRMED", "source_id": source.id,
                        "canonical_transaction_id": transaction.id,
                        "idempotent_replay": True, "recorded_at": recorded}
        try:
            self.ledger.link_reviewed_source(
                int(source_id), int(canonical_transaction_id), actor=actor,
                reason=reason, recorded_at=recorded)
        except ValueError as exc:
            raise review_required(str(exc), source_id=int(source_id),
                                  transaction_id=int(canonical_transaction_id)) from exc
        return {"status": "CONFIRMED", "source_id": int(source_id),
                "canonical_transaction_id": int(canonical_transaction_id),
                "idempotent_replay": False, "recorded_at": recorded}
