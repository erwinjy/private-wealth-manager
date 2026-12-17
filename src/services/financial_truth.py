"""Single deterministic household Financial Truth View.

Verified snapshots, posted balances and outstanding obligations remain separate.
Every query is scoped by economic owner and reconstructed at its requested time;
estimated evidence never replaces verified financial truth.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import json
from sqlalchemy import func, select

from src.models.entities import (
    Account, CanonicalTransaction, FixedAsset, FixedAssetValuation, FundFlowRelation,
    JournalEntry, JournalLine, LiabilityAccount, LiabilitySnapshot, Payable,
    PayableSettlement, Person, Receivable, ReceivableSettlement, Reconciliation,
    Snapshot, TransactionGroup, TruthSuspense,
)
from src.services.obligation_reconciliation import (
    CURRENT_STATE_VALIDATION, HISTORICAL_RECONSTRUCTION, inspect_obligation,
)
from src.services.fixed_assets import (
    fixed_asset_state_at, future_economic_valuation_ids,
    verified_valuation_has_transaction,
)


ZERO = Decimal(0)


def _cutoff(value):
    text = str(value)
    if len(text) == 10:
        return text + "T23:59:59.999999+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError("Financial Truth timestamp must include timezone")
    return parsed.astimezone(timezone.utc).isoformat()


class FinancialTruthService:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def _latest_snapshot(session, model, owner_column, owner_id, day, *criteria,
                         knowledge_cutoff=None):
        query = select(model).where(owner_column == owner_id, model.captured_at <= day, *criteria)
        if knowledge_cutoff is not None and hasattr(model, "created_at"):
            query = query.where(model.created_at <= knowledge_cutoff)
        return session.scalar(query.order_by(model.captured_at.desc(), model.id.desc()))

    @staticmethod
    def _scope_owner_ids(session, scope):
        return set(session.scalars(select(Person.id).where(Person.scope == scope)))

    def _derived_reconciliation_suspense(self, session, scope, day, currency):
        """Project reconciliation gaps without mutating financial truth reads."""
        owners = self._scope_owner_ids(session, scope)
        rows = session.scalars(select(Reconciliation).where(
            Reconciliation.date <= day,
            Reconciliation.status.in_(("SUGGESTED", "NEEDS_RECONCILIATION")))).all()
        projected = []
        for row in rows:
            account = session.get(Account, row.account_id)
            if not account or account.owner_id not in owners or account.currency != currency:
                continue
            projected.append({
                "id": f"reconciliation:{row.id}", "amount": row.difference,
                "reason": row.explanation, "source": "RECONCILIATION",
                "as_of": row.date,
            })
        return projected

    @staticmethod
    def _obligation_balance(session, model, settlement_model, relation_field, scope, cutoff,
                            currency, knowledge_cutoff=None):
        obligations = session.scalars(select(model).join(TransactionGroup).where(
            TransactionGroup.scope == scope, model.currency == currency)).all()
        total = ZERO
        contradictions = []
        for row in obligations:
            creation = session.execute(select(
                CanonicalTransaction.effective_at,
                CanonicalTransaction.occurred_at,
                CanonicalTransaction.recorded_at,
                CanonicalTransaction.created_at,
            ).join(
                FundFlowRelation, FundFlowRelation.transaction_id == CanonicalTransaction.id).where(
                getattr(FundFlowRelation, relation_field) == row.id).order_by(
                CanonicalTransaction.effective_at, CanonicalTransaction.id)).first()
            if creation is None:
                # Legacy rows may predate relation edges; their own append time is
                # the narrowest available knowledge boundary.
                effective_creation = row.created_at
                recorded_creation = row.created_at
            else:
                effective_creation = creation.effective_at or creation.occurred_at
                recorded_creation = creation.recorded_at or creation.created_at
            if effective_creation > cutoff:
                continue
            if knowledge_cutoff is not None and recorded_creation > knowledge_cutoff:
                continue
            kind = "RECEIVABLE" if model is Receivable else "PAYABLE"
            # A current restatement may compare the stored subledger only when
            # its economic cutoff covers every currently known economic fact
            # for this position. Historical-knowledge views always reconstruct
            # solely from cutoff-compatible immutable facts.
            account_code = (f"ASSET:receivable:{row.id}" if kind == "RECEIVABLE"
                            else f"LIABILITY:payable:{row.id}")
            latest_settlement = session.scalar(select(
                func.max(settlement_model.effective_at)).where(
                getattr(settlement_model, relation_field) == row.id))
            latest_reversal = session.scalar(select(
                func.max(CanonicalTransaction.effective_at)).join(
                FundFlowRelation,
                FundFlowRelation.transaction_id == CanonicalTransaction.id).where(
                getattr(FundFlowRelation, relation_field) == row.id,
                FundFlowRelation.relation_type == f"{kind}_REVERSAL"))
            latest_ledger = session.scalar(select(func.max(JournalEntry.effective_at)).join(
                JournalLine, JournalLine.entry_id == JournalEntry.id).where(
                JournalLine.account_code == account_code))
            latest_facts = [value for value in (
                effective_creation, latest_settlement, latest_reversal, latest_ledger)
                if value is not None]
            covers_current_facts = all(value <= cutoff for value in latest_facts)
            reconciliation_mode = (
                CURRENT_STATE_VALIDATION
                if knowledge_cutoff is None and covers_current_facts
                else HISTORICAL_RECONSTRUCTION
            )
            position = inspect_obligation(
                session, kind, row.id, mode=reconciliation_mode, economic_cutoff=cutoff,
                knowledge_cutoff=knowledge_cutoff)
            total += position.remaining_amount
            if not position.is_reconciled:
                contradictions.append(position.as_dict())
        return total, contradictions

    def view(self, scope, day, currency="CNY", *, knowledge_as_of=None):
        """Return restated economic truth, optionally bounded by knowledge time.

        With no ``knowledge_as_of`` this is the current restatement of economic
        state at ``day``. Supplying it reconstructs what was recorded by that
        knowledge cutoff without changing the economic cutoff.
        """
        day_key = str(day)[:10]
        cutoff = _cutoff(day)
        knowledge_cutoff = _cutoff(knowledge_as_of) if knowledge_as_of is not None else None
        cash = investment = other_assets = non_financial_assets = ZERO
        missing = []
        stale = []
        estimates = []
        with self.db.session() as session:
            owners = self._scope_owner_ids(session, scope)
            accounts = session.scalars(select(Account).where(
                Account.active.is_(True), Account.currency == currency,
                Account.owner_id.in_(owners) if owners else Account.id.is_(None))).all()
            for account in accounts:
                latest_any = self._latest_snapshot(session, Snapshot, Snapshot.account_id,
                    account.id, day_key, knowledge_cutoff=knowledge_cutoff)
                snap = self._latest_snapshot(session, Snapshot, Snapshot.account_id, account.id, day_key,
                    Snapshot.verification_status == "VERIFIED", knowledge_cutoff=knowledge_cutoff)
                if latest_any is not None and latest_any.verification_status != "VERIFIED":
                    estimates.append({"kind": "ACCOUNT", "id": account.id,
                                      "as_of": latest_any.captured_at,
                                      "value": latest_any.total_asset,
                                      "status": latest_any.verification_status})
                if snap is None or snap.total_asset is None:
                    missing.append({"kind": "ACCOUNT", "id": account.id, "name": account.name})
                    continue
                if snap.captured_at != day_key:
                    stale.append({"kind": "ACCOUNT", "id": account.id, "as_of": snap.captured_at})
                total = snap.total_asset
                explicit_cash = snap.cash if snap.cash is not None else ZERO
                account_kind = (account.account_type + " " + account.institution_type).lower()
                if any(word in account_kind for word in ("投资", "证券", "理财")):
                    if explicit_cash < ZERO or explicit_cash > total:
                        missing.append({"kind": "ACCOUNT_SPLIT", "id": account.id, "name": account.name})
                        other_assets += total
                    else:
                        cash += explicit_cash
                        investment += total - explicit_cash
                elif any(word in account_kind for word in ("现金", "银行", "支付", "存款")):
                    cash += total
                else:
                    other_assets += total

            liabilities = ZERO
            liability_accounts = session.scalars(select(LiabilityAccount).where(
                LiabilityAccount.currency == currency,
                LiabilityAccount.owner_id.in_(owners) if owners else LiabilityAccount.id.is_(None))).all()
            for account in liability_accounts:
                snap = self._latest_snapshot(session, LiabilitySnapshot,
                    LiabilitySnapshot.liability_id, account.id, day_key,
                    knowledge_cutoff=knowledge_cutoff)
                if snap is None:
                    missing.append({"kind": "LIABILITY", "id": account.id, "name": account.name})
                else:
                    liabilities += snap.balance
                    if snap.captured_at != day_key:
                        stale.append({"kind": "LIABILITY", "id": account.id, "as_of": snap.captured_at})

            receivables, receivable_contradictions = self._obligation_balance(
                session, Receivable, ReceivableSettlement,
                "receivable_id", scope, cutoff, currency, knowledge_cutoff)
            payables, payable_contradictions = self._obligation_balance(
                session, Payable, PayableSettlement,
                "payable_id", scope, cutoff, currency, knowledge_cutoff)
            obligation_contradictions = receivable_contradictions + payable_contradictions
            suspense_query = select(TruthSuspense).where(
                TruthSuspense.scope == scope, TruthSuspense.currency == currency,
                TruthSuspense.as_of <= day_key, TruthSuspense.status == "REVIEW_REQUIRED")
            if knowledge_cutoff is not None:
                suspense_query = suspense_query.where(TruthSuspense.created_at <= knowledge_cutoff)
            suspense_rows = session.scalars(suspense_query).all()
            suspense_items = [{
                "id": row.id, "amount": row.amount, "reason": row.reason,
                "source": row.source, "as_of": row.as_of,
            } for row in suspense_rows]
            persisted_identities = {
                row.identity for row in suspense_rows
                if row.source == "RECONCILIATION"
            }
            suspense_items.extend(
                item for item in self._derived_reconciliation_suspense(
                    session, scope, day_key, currency)
                if item["id"] not in persisted_identities
            )

            fixed_asset_rows = []
            fixed_assets = session.scalars(select(FixedAsset).where(
                FixedAsset.currency == currency,
                FixedAsset.owner_id.in_(owners) if owners else FixedAsset.id.is_(None))).all()
            for asset in fixed_assets:
                lifecycle = fixed_asset_state_at(
                    session, asset, scope, cutoff, knowledge_cutoff)
                if lifecycle == "REVIEW_REQUIRED":
                    missing.append({"kind": "FIXED_ASSET_LIFECYCLE", "id": asset.id,
                                    "name": asset.name})
                    continue
                if lifecycle != "ACTIVE":
                    continue
                excluded_ids, valuation_link_conflict = future_economic_valuation_ids(
                    session, asset, scope, cutoff, knowledge_cutoff)
                if valuation_link_conflict:
                    missing.append({"kind": "FIXED_ASSET_ECONOMIC_VALUATION_LINK",
                                    "id": asset.id})
                    continue
                valuation_query = select(FixedAssetValuation).where(
                    FixedAssetValuation.asset_id == asset.id,
                    FixedAssetValuation.valuation_as_of <= day_key)
                if excluded_ids:
                    valuation_query = valuation_query.where(
                        FixedAssetValuation.id.not_in(excluded_ids))
                if knowledge_cutoff is not None:
                    valuation_query = valuation_query.where(
                        FixedAssetValuation.created_at <= knowledge_cutoff)
                valuation = session.scalar(valuation_query.order_by(
                    FixedAssetValuation.valuation_as_of.desc(),
                    FixedAssetValuation.id.desc()).limit(1))
                if valuation is None:
                    missing.append({"kind": "FIXED_ASSET", "id": asset.id, "name": asset.name})
                    continue
                try:
                    valuation_sources = json.loads(valuation.valuation_sources or "[]")
                except (TypeError, ValueError):
                    valuation_sources = None
                if (not isinstance(valuation_sources, list) or not valuation_sources or
                        any(not isinstance(source, str) or not source.strip()
                            for source in valuation_sources)):
                    missing.append({"kind": "FIXED_ASSET_VALUATION_EVIDENCE",
                                    "id": asset.id, "valuation_id": valuation.id})
                    continue
                if not verified_valuation_has_transaction(
                        session, asset, valuation, scope):
                    missing.append({"kind": "FIXED_ASSET_VERIFIED_PROVENANCE",
                                    "id": asset.id, "valuation_id": valuation.id})
                    continue
                non_financial_assets += valuation.market_value
                effective_status = valuation.valuation_status
                if effective_status not in {"VERIFIED", "OFFICIAL", "UNKNOWN"}:
                    age = (date.fromisoformat(day_key) - date.fromisoformat(valuation.valuation_as_of)).days
                    if age > 180:
                        effective_status = "STALE"
                        stale.append({"kind": "FIXED_ASSET", "id": asset.id,
                                      "as_of": valuation.valuation_as_of})
                if effective_status not in {"VERIFIED", "OFFICIAL"}:
                    estimates.append({"kind": "FIXED_ASSET", "id": asset.id,
                                      "as_of": valuation.valuation_as_of,
                                      "value": valuation.market_value,
                                      "status": effective_status})
                fixed_asset_rows.append({"id": asset.id, "name": asset.name,
                    "asset_type": asset.asset_type, "market_value": valuation.market_value,
                    "status": effective_status, "as_of": valuation.valuation_as_of})

        financial_assets = cash + investment + other_assets
        investable_financial_assets = financial_assets
        assets = financial_assets + non_financial_assets
        net_worth = assets + receivables - liabilities - payables
        requires_review = bool(missing or suspense_items or estimates or obligation_contradictions)
        return {"scope": scope, "as_of": day_key,
                "truth_mode": ("HISTORICAL_KNOWLEDGE_TRUTH" if knowledge_cutoff is not None
                               else "RESTATED_ECONOMIC_TRUTH"),
                "knowledge_as_of": knowledge_cutoff, "currency": currency,
                "cash": cash, "investment_assets": investment, "other_assets": other_assets,
                "financial_assets": financial_assets,
                "non_financial_assets": non_financial_assets,
                "investable_financial_assets": investable_financial_assets,
                "fixed_assets": fixed_asset_rows,
                "assets": assets, "receivables": receivables, "liabilities": liabilities,
                "payables": payables, "net_worth": net_worth,
                "unreconciled": sum((abs(row["amount"]) for row in suspense_items), ZERO),
                "suspense": suspense_items,
                "estimates": estimates, "missing": missing, "stale": stale,
                "reconciliation_contradictions": obligation_contradictions,
                "obligation_reconciliation_holds": not obligation_contradictions,
                "status": "REVIEW_REQUIRED" if requires_review else "STALE" if stale else "VERIFIED",
                "identity_holds": net_worth == assets + receivables - liabilities - payables}
