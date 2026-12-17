"""S10 household, planning, protection and attention application boundary.

Operational declarations are append-only evidence. Forecasts are analytical
projections, never CanonicalTransaction, JournalEntry or Financial Truth.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import calendar
from decimal import Decimal
import re

from sqlalchemy import and_, func, inspect, select

from src.application.services.s04_services import S04ApplicationService, _scope
from src.models.entities import (
    AttentionAction, BudgetAssumptionEvidence, HouseholdRelationshipEvidence,
    InsurancePolicyEvidence, LiabilityAccount, Person, PlanningGoalEvidence,
)
from src.services.ledger import decimal_value


_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_QUALITY = {"MANUAL_CONFIRMED", "ESTIMATED", "REVIEW_REQUIRED"}
_FLOW = {"INCOME", "EXPENSE"}
_ATTENTION_ACTION = {"DISMISS", "CONFIRM"}


def _required(value, name: str, maximum: int = 256) -> str:
    text = str(value or "").strip()
    if not text or len(text) > maximum:
        raise ValueError(f"{name} must be nonempty and at most {maximum} characters")
    return text


def _key(value, name: str) -> str:
    text = _required(value, name, 128)
    if not _KEY.fullmatch(text):
        raise ValueError(f"{name} has invalid characters")
    return text


def _instant(value, name: str) -> str:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a timezone-aware timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware timestamp")
    return parsed.astimezone(timezone.utc).isoformat()


def _cutoff(value, name: str) -> str:
    text = str(value)
    if len(text) == 10:
        date.fromisoformat(text)
        return text + "T23:59:59.999999+00:00"
    return _instant(value, name)


def _day(value, name: str) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be YYYY-MM-DD") from exc


def _month(value, name: str) -> str:
    text = str(value)
    if not re.fullmatch(r"\d{4}-\d{2}", text):
        raise ValueError(f"{name} must be YYYY-MM")
    date.fromisoformat(text + "-01")
    return text


def _money(value, name: str) -> Decimal:
    amount = decimal_value(value, nonnegative=True)
    if amount is None:
        raise ValueError(f"{name} is required")
    return amount


def _page(limit: int, cursor: int) -> None:
    if type(limit) is not int or type(cursor) is not int or not 1 <= limit <= 200 or cursor < 0:
        raise ValueError("bounded page requires limit 1..200 and nonnegative cursor")


def _person(session, person_id: int, scope: str) -> Person:
    if type(person_id) is not int or person_id <= 0:
        raise ValueError("person_id must be a positive integer")
    person = session.scalar(select(Person).where(
        Person.id == person_id, Person.scope == scope, Person.active.is_(True)).limit(1))
    if person is None:
        raise LookupError("person is unavailable in requested scope")
    return person


def _quality(value) -> str:
    status = _required(value, "evidence_quality", 32)
    if status not in _QUALITY:
        # User-entered text or an unverified document reference cannot claim
        # verified statement authority through this public S10 API.
        raise ValueError("unsupported evidence quality; verification requires independent evidence")
    return status


def _serialize(row, names) -> dict:
    return {name: getattr(row, name) for name in names}


class S10ApplicationService:
    def __init__(self, db):
        self.db = db

    def require_operational_schema(self) -> None:
        """Refuse to expose S10 routes until the additive tables exist."""
        required = {"household_relationship_evidence", "planning_goal_evidence",
                    "budget_assumption_evidence", "insurance_policy_evidence",
                    "attention_actions"}
        with self.db.engine.connect() as connection:
            missing = required - set(inspect(connection).get_table_names())
        if missing:
            raise RuntimeError("S10 operational migration is required before serving routes: "
                               + ", ".join(sorted(missing)))

    def register_member(self, *, scope: str, code: str, display_name: str,
                        related_person_id: int, relation_type: str,
                        beneficiary: bool, source_reference: str,
                        evidence_quality: str, effective_at: str,
                        recorded_at: str) -> dict:
        scope = _scope(scope)
        code = _key(code, "member code")
        display_name = _required(display_name, "display_name")
        relation_type = _required(relation_type, "relation_type", 64)
        source_reference = _required(source_reference, "source_reference")
        quality = _quality(evidence_quality)
        effective = _instant(effective_at, "effective_at")
        recorded = _instant(recorded_at, "recorded_at")
        if type(beneficiary) is not bool:
            raise ValueError("beneficiary must be boolean")
        with self.db.session() as session:
            _person(session, related_person_id, scope)
            if session.scalar(select(Person.id).where(
                    Person.scope == scope, Person.code == code).limit(1)) is not None:
                raise ValueError("member code already exists")
            member = Person(scope=scope, code=code, display_name=display_name,
                            kind="HOUSEHOLD_MEMBER", active=True)
            session.add(member)
            session.flush()
            relation = HouseholdRelationshipEvidence(
                scope=scope, relation_key=f"member:{code}", person_id=member.id,
                related_person_id=related_person_id, relation_type=relation_type,
                beneficiary=beneficiary, source_reference=source_reference,
                evidence_quality=quality, effective_at=effective,
                recorded_at=recorded)
            session.add(relation)
            session.flush()
            return {"person_id": member.id, "relationship_id": relation.id,
                    "scope": scope, "evidence_quality": quality}

    def members(self, *, scope: str, economic_as_of: str,
                knowledge_as_of: str | None = None, limit: int = 100,
                cursor: int = 0) -> dict:
        _page(limit, cursor)
        scope = _scope(scope)
        economic = _cutoff(economic_as_of, "economic_as_of")
        knowledge = _cutoff(knowledge_as_of, "knowledge_as_of") if knowledge_as_of else None
        with self.db.session() as session:
            query = select(HouseholdRelationshipEvidence, Person).join(
                Person, Person.id == HouseholdRelationshipEvidence.person_id).where(
                HouseholdRelationshipEvidence.scope == scope,
                Person.scope == scope,
                HouseholdRelationshipEvidence.id > cursor,
                HouseholdRelationshipEvidence.effective_at <= economic)
            if knowledge:
                query = query.where(HouseholdRelationshipEvidence.recorded_at <= knowledge,
                                    HouseholdRelationshipEvidence.created_at <= knowledge,
                                    Person.created_at <= knowledge)
            rows = session.execute(query.order_by(
                HouseholdRelationshipEvidence.id).limit(limit + 1)).all()
            page = rows[:limit]
            return {"items": [{"person_id": person.id,
                                "code": person.code, "display_name": person.display_name,
                                **_serialize(relation, (
                                    "id", "related_person_id", "relation_type",
                                    "beneficiary", "source_reference", "evidence_quality",
                                    "effective_at", "recorded_at"))}
                               for relation, person in page],
                    "next_cursor": page[-1][0].id if len(rows) > limit else None,
                    "scope": scope, "economic_as_of": economic_as_of,
                    "knowledge_as_of": knowledge_as_of}

    def create_goal(self, *, scope: str, goal_key: str, title: str,
                    goal_type: str, person_id: int, target_amount,
                    target_date: str, source_reference: str,
                    evidence_quality: str, effective_at: str,
                    recorded_at: str, currency: str = "CNY") -> dict:
        scope = _scope(scope)
        key = _key(goal_key, "goal_key")
        title = _required(title, "title")
        kind = _required(goal_type, "goal_type", 64)
        target = _money(target_amount, "target_amount")
        due = _day(target_date, "target_date")
        source = _required(source_reference, "source_reference")
        quality = _quality(evidence_quality)
        effective = _instant(effective_at, "effective_at")
        recorded = _instant(recorded_at, "recorded_at")
        currency = _required(currency, "currency", 8)
        with self.db.session() as session:
            _person(session, person_id, scope)
            if session.scalar(select(PlanningGoalEvidence.id).where(
                    PlanningGoalEvidence.scope == scope,
                    PlanningGoalEvidence.goal_key == key).limit(1)) is not None:
                raise ValueError("goal_key already exists; corrections need a new evidence key")
            row = PlanningGoalEvidence(
                scope=scope, goal_key=key, title=title, goal_type=kind,
                person_id=person_id, target_amount=target, target_date=due,
                currency=currency, source_reference=source, evidence_quality=quality,
                effective_at=effective, recorded_at=recorded)
            session.add(row)
            session.flush()
            return {"id": row.id, "goal_key": key, "scope": scope,
                    "evidence_quality": quality}

    def goals(self, *, scope: str, economic_as_of: str,
              knowledge_as_of: str | None = None, limit: int = 100,
              cursor: int = 0) -> dict:
        return self._evidence_page(PlanningGoalEvidence, scope, economic_as_of,
                                   knowledge_as_of, limit, cursor, (
            "id", "goal_key", "title", "goal_type", "person_id", "target_amount",
            "target_date", "currency", "source_reference", "evidence_quality",
            "effective_at", "recorded_at"))

    def create_budget(self, *, scope: str, budget_key: str, person_id: int,
                      category: str, flow_kind: str, monthly_amount,
                      start_month: str, end_month: str, source_reference: str,
                      evidence_quality: str, effective_at: str,
                      recorded_at: str, currency: str = "CNY") -> dict:
        scope = _scope(scope)
        key = _key(budget_key, "budget_key")
        category = _required(category, "category")
        if flow_kind not in _FLOW:
            raise ValueError("flow_kind must be INCOME or EXPENSE")
        amount = _money(monthly_amount, "monthly_amount")
        start = _month(start_month, "start_month")
        end = _month(end_month, "end_month")
        if end < start:
            raise ValueError("end_month precedes start_month")
        source = _required(source_reference, "source_reference")
        quality = _quality(evidence_quality)
        effective = _instant(effective_at, "effective_at")
        recorded = _instant(recorded_at, "recorded_at")
        currency = _required(currency, "currency", 8)
        with self.db.session() as session:
            _person(session, person_id, scope)
            if session.scalar(select(BudgetAssumptionEvidence.id).where(
                    BudgetAssumptionEvidence.scope == scope,
                    BudgetAssumptionEvidence.budget_key == key).limit(1)) is not None:
                raise ValueError("budget_key already exists; corrections need a new evidence key")
            row = BudgetAssumptionEvidence(
                scope=scope, budget_key=key, person_id=person_id,
                category=category, flow_kind=flow_kind, monthly_amount=amount,
                start_month=start, end_month=end, currency=currency,
                source_reference=source, evidence_quality=quality,
                effective_at=effective, recorded_at=recorded)
            session.add(row)
            session.flush()
            return {"id": row.id, "budget_key": key, "scope": scope,
                    "evidence_quality": quality}

    def budgets(self, *, scope: str, economic_as_of: str,
                knowledge_as_of: str | None = None, limit: int = 100,
                cursor: int = 0) -> dict:
        return self._evidence_page(BudgetAssumptionEvidence, scope, economic_as_of,
                                   knowledge_as_of, limit, cursor, (
            "id", "budget_key", "person_id", "category", "flow_kind",
            "monthly_amount", "start_month", "end_month", "currency",
            "source_reference", "evidence_quality", "effective_at", "recorded_at"))

    def forecast(self, *, scope: str, economic_as_of: str, month: str,
                 knowledge_as_of: str | None = None, currency: str = "CNY") -> dict:
        scope = _scope(scope)
        month = _month(month, "month")
        economic = _cutoff(economic_as_of, "economic_as_of")
        knowledge = _cutoff(knowledge_as_of, "knowledge_as_of") if knowledge_as_of else None
        income = expense = Decimal("0")
        sources = []
        cursor = 0
        with self.db.session() as session:
            while True:
                query = select(BudgetAssumptionEvidence).where(
                    BudgetAssumptionEvidence.scope == scope,
                    BudgetAssumptionEvidence.currency == currency,
                    BudgetAssumptionEvidence.start_month <= month,
                    BudgetAssumptionEvidence.end_month >= month,
                    BudgetAssumptionEvidence.effective_at <= economic,
                    BudgetAssumptionEvidence.id > cursor)
                if knowledge:
                    query = query.where(BudgetAssumptionEvidence.recorded_at <= knowledge,
                                        BudgetAssumptionEvidence.created_at <= knowledge)
                rows = session.scalars(query.order_by(
                    BudgetAssumptionEvidence.id).limit(200)).all()
                for row in rows:
                    if row.flow_kind == "INCOME":
                        income += row.monthly_amount
                    elif row.flow_kind == "EXPENSE":
                        expense += row.monthly_amount
                    else:
                        raise ValueError("contradictory budget flow kind")
                    sources.append({"budget_id": row.id, "quality": row.evidence_quality,
                                    "source_reference": row.source_reference})
                    if len(sources) > 2000:
                        return {"status": "REVIEW_REQUIRED",
                                "reason": "FORECAST_SOURCE_LIMIT",
                                "truth_mode": "FORWARD_ASSUMPTION_FORECAST",
                                "month": month, "income": None, "expense": None,
                                "net_cash_flow": None, "currency": currency,
                                "sources": sources[:2000],
                                "economic_as_of": economic_as_of,
                                "knowledge_as_of": knowledge_as_of,
                                "is_financial_truth": False}
                if not rows:
                    break
                cursor = rows[-1].id
                if len(rows) < 200:
                    break
        status = ("REVIEW_REQUIRED" if any(
            row["quality"] == "REVIEW_REQUIRED" for row in sources)
            else "FORECAST" if sources else "INSUFFICIENT_EVIDENCE")
        return {"status": status, "truth_mode": "FORWARD_ASSUMPTION_FORECAST",
                "month": month, "income": income if status == "FORECAST" else None,
                "expense": expense if status == "FORECAST" else None,
                "net_cash_flow": income - expense if status == "FORECAST" else None,
                "currency": currency, "sources": sources,
                "economic_as_of": economic_as_of, "knowledge_as_of": knowledge_as_of,
                "is_financial_truth": False}

    def create_policy(self, *, scope: str, policy_key: str,
                      insured_person_id: int, beneficiary_person_id: int | None,
                      protection_type: str, provider: str, coverage_amount,
                      coverage_start: str, source_reference: str,
                      evidence_quality: str, effective_at: str,
                      recorded_at: str, annual_premium=None,
                      coverage_end: str | None = None, currency: str = "CNY") -> dict:
        scope = _scope(scope)
        key = _key(policy_key, "policy_key")
        protection_type = _required(protection_type, "protection_type", 64)
        provider = _required(provider, "provider")
        coverage = _money(coverage_amount, "coverage_amount")
        premium = (_money(annual_premium, "annual_premium")
                   if annual_premium is not None else None)
        start = _day(coverage_start, "coverage_start")
        end = _day(coverage_end, "coverage_end") if coverage_end else None
        if end is not None and end < start:
            raise ValueError("coverage_end precedes coverage_start")
        source = _required(source_reference, "source_reference")
        quality = _quality(evidence_quality)
        effective = _instant(effective_at, "effective_at")
        recorded = _instant(recorded_at, "recorded_at")
        currency = _required(currency, "currency", 8)
        with self.db.session() as session:
            _person(session, insured_person_id, scope)
            if beneficiary_person_id is not None:
                _person(session, beneficiary_person_id, scope)
            if session.scalar(select(InsurancePolicyEvidence.id).where(
                    InsurancePolicyEvidence.scope == scope,
                    InsurancePolicyEvidence.policy_key == key).limit(1)) is not None:
                raise ValueError("policy_key already exists; corrections need a new evidence key")
            row = InsurancePolicyEvidence(
                scope=scope, policy_key=key, insured_person_id=insured_person_id,
                beneficiary_person_id=beneficiary_person_id,
                protection_type=protection_type, provider=provider,
                coverage_amount=coverage, annual_premium=premium, currency=currency,
                coverage_start=start, coverage_end=end, source_reference=source,
                evidence_quality=quality, effective_at=effective,
                recorded_at=recorded)
            session.add(row)
            session.flush()
            return {"id": row.id, "policy_key": key, "scope": scope,
                    "evidence_quality": quality}

    def policies(self, *, scope: str, economic_as_of: str,
                 knowledge_as_of: str | None = None, limit: int = 100,
                 cursor: int = 0) -> dict:
        return self._evidence_page(InsurancePolicyEvidence, scope, economic_as_of,
                                   knowledge_as_of, limit, cursor, (
            "id", "policy_key", "insured_person_id", "beneficiary_person_id",
            "protection_type", "provider", "coverage_amount", "annual_premium",
            "currency", "coverage_start", "coverage_end", "source_reference",
            "evidence_quality", "effective_at", "recorded_at"))

    def coverage_gap(self, *, scope: str, person_id: int, economic_as_of: str,
                     knowledge_as_of: str | None = None,
                     currency: str = "CNY") -> dict:
        scope = _scope(scope)
        economic = _cutoff(economic_as_of, "economic_as_of")
        knowledge = _cutoff(knowledge_as_of, "knowledge_as_of") if knowledge_as_of else None
        day = economic[:10]
        with self.db.session() as session:
            _person(session, person_id, scope)
            goals = session.scalars(select(PlanningGoalEvidence).where(
                PlanningGoalEvidence.scope == scope,
                PlanningGoalEvidence.person_id == person_id,
                PlanningGoalEvidence.goal_type == "PROTECTION",
                PlanningGoalEvidence.currency == currency,
                PlanningGoalEvidence.effective_at <= economic,
                *([PlanningGoalEvidence.recorded_at <= knowledge,
                   PlanningGoalEvidence.created_at <= knowledge] if knowledge else [])
            ).order_by(PlanningGoalEvidence.id).limit(201)).all()
            policies = session.scalars(select(InsurancePolicyEvidence).where(
                InsurancePolicyEvidence.scope == scope,
                InsurancePolicyEvidence.insured_person_id == person_id,
                InsurancePolicyEvidence.currency == currency,
                InsurancePolicyEvidence.coverage_start <= day,
                InsurancePolicyEvidence.effective_at <= economic,
                *([InsurancePolicyEvidence.recorded_at <= knowledge,
                   InsurancePolicyEvidence.created_at <= knowledge] if knowledge else [])
            ).order_by(InsurancePolicyEvidence.id).limit(201)).all()
            if len(goals) > 200 or len(policies) > 200:
                return {"status": "REVIEW_REQUIRED", "reason": "COVERAGE_PAGE_LIMIT",
                        "declared_gap": None, "person_id": person_id,
                        "economic_as_of": economic_as_of,
                        "knowledge_as_of": knowledge_as_of}
            active = [row for row in policies if row.coverage_end is None or row.coverage_end >= day]
            if not goals:
                return {"status": "UNKNOWN", "reason": "PROTECTION_TARGET_MISSING",
                        "declared_gap": None, "person_id": person_id,
                        "economic_as_of": economic_as_of,
                        "knowledge_as_of": knowledge_as_of}
            if not active:
                return {"status": "REVIEW_REQUIRED", "reason": "POLICY_EVIDENCE_MISSING",
                        "declared_gap": None, "person_id": person_id,
                        "economic_as_of": economic_as_of,
                        "knowledge_as_of": knowledge_as_of}
            target = sum((row.target_amount for row in goals), Decimal("0"))
            declared = sum((row.coverage_amount for row in active), Decimal("0"))
            review = any(row.evidence_quality == "REVIEW_REQUIRED"
                         for row in [*goals, *active])
            return {"status": "REVIEW_REQUIRED" if review else "ESTIMATED",
                    "reason": "DECLARED_POLICY_COVERAGE_ONLY",
                    "declared_gap": None if review else target - declared, "target": target,
                    "declared_coverage": declared, "person_id": person_id,
                    "goal_ids": [row.id for row in goals],
                    "policy_ids": [row.id for row in active],
                    "source_quality": [row.evidence_quality for row in active],
                    "economic_as_of": economic_as_of,
                    "knowledge_as_of": knowledge_as_of,
                    "is_verified_coverage": False}

    def attention(self, *, scope: str, economic_as_of: str,
                  knowledge_as_of: str | None = None, limit: int = 100,
                  cursor: str | None = None) -> dict:
        """Core contradictions, policy reviews, and obligations, keyset paged."""
        _page(limit, 0)
        if cursor is not None and not re.fullmatch(
                r"CORE|INSURANCE:[1-9]\d*|OBLIGATION:[1-9]\d*", cursor):
            raise ValueError("invalid attention cursor")
        scope = _scope(scope)
        economic = _cutoff(economic_as_of, "economic_as_of")
        knowledge = _cutoff(knowledge_as_of, "knowledge_as_of") if knowledge_as_of else None
        day = date.fromisoformat(str(economic_as_of)[:10])
        items = []
        core_included = False
        if cursor is None:
            core = S04ApplicationService(self.db).attention_required(
                scope=scope, economic_as_of=economic_as_of,
                knowledge_as_of=knowledge_as_of)
            if core["items"]:
                items.append({"item_key": "core-financial:" + day.isoformat(),
                              "kind": "CORE_FINANCIAL_REVIEW",
                              "status": "REVIEW_REQUIRED", "core_issue_count": len(core["items"]),
                              "reason": "SEE_CORE_ATTENTION_FOR_CORRECTION"})
                core_included = True
                if len(items) == limit:
                    return {"items": items, "next_cursor": "CORE", "scope": scope,
                            "economic_as_of": economic_as_of,
                            "knowledge_as_of": knowledge_as_of,
                            "core_attention_endpoint": "/attention-required",
                            "core_attention_included": True}
        with self.db.session() as session:
            if cursor is None or cursor == "CORE" or cursor.startswith("INSURANCE:"):
                start_id = int(cursor.split(":", 1)[1]) if cursor and cursor.startswith(
                    "INSURANCE:") else 0
                slots = limit - len(items)
                query = select(InsurancePolicyEvidence).where(
                    InsurancePolicyEvidence.scope == scope,
                    InsurancePolicyEvidence.id > start_id,
                    InsurancePolicyEvidence.effective_at <= economic,
                    InsurancePolicyEvidence.evidence_quality != "VERIFIED_STATEMENT")
                if knowledge:
                    query = query.where(InsurancePolicyEvidence.recorded_at <= knowledge,
                                        InsurancePolicyEvidence.created_at <= knowledge)
                rows = session.scalars(query.order_by(
                    InsurancePolicyEvidence.id).limit(slots + 1)).all()
                actions = self._latest_actions(session, scope,
                    [f"insurance-policy:{policy.id}" for policy in rows[:slots]], economic, knowledge)
                for policy in rows[:slots]:
                    key = f"insurance-policy:{policy.id}"
                    action = actions.get(key)
                    items.append({"item_key": key, "kind": "PROTECTION_REVIEW",
                                  "status": "REVIEW_REQUIRED", "policy_id": policy.id,
                                  "source_reference": policy.source_reference,
                                  "evidence_quality": policy.evidence_quality,
                                  "action": action.action if action else None,
                                  "action_id": action.id if action else None})
                if len(rows) > slots or len(items) == limit:
                    last = rows[slots - 1].id if slots else start_id
                    return {"items": items, "next_cursor": f"INSURANCE:{last}",
                            "scope": scope, "economic_as_of": economic_as_of,
                            "knowledge_as_of": knowledge_as_of,
                            "core_attention_endpoint": "/attention-required",
                            "core_attention_included": core_included}

            start_id = int(cursor.split(":", 1)[1]) if cursor and cursor.startswith(
                "OBLIGATION:") else 0
            slots = limit - len(items)
            query = select(LiabilityAccount).join(
                Person, Person.id == LiabilityAccount.owner_id).where(
                Person.scope == scope, LiabilityAccount.id > start_id)
            if knowledge:
                query = query.where(LiabilityAccount.created_at <= knowledge,
                                    Person.created_at <= knowledge)
            rows = session.scalars(query.order_by(
                LiabilityAccount.id).limit(slots + 1)).all()
            scanned = rows[:slots]
            actions = self._latest_actions(session, scope,
                [f"liability:{liability.id}:{day.strftime('%Y-%m')}" for liability in scanned], economic, knowledge)
            for liability in scanned:
                reason, due = self._obligation_attention(liability.due_day, day)
                if reason is None:
                    continue
                key = f"liability:{liability.id}:{day.strftime('%Y-%m')}"
                action = actions.get(key)
                items.append({"item_key": key, "kind": "UPCOMING_OBLIGATION",
                              "status": "REVIEW_REQUIRED", "liability_id": liability.id,
                              "reason": reason, "due_date": due,
                              "action": action.action if action else None,
                              "action_id": action.id if action else None})
            return {"items": items,
                    "next_cursor": (f"OBLIGATION:{scanned[-1].id}"
                                    if len(rows) > slots and scanned else None),
                    "scope": scope, "economic_as_of": economic_as_of,
                    "knowledge_as_of": knowledge_as_of,
                    "core_attention_endpoint": "/attention-required",
                    "core_attention_included": core_included}

    @staticmethod
    def _latest_action(session, scope, key, economic, knowledge):
        return S10ApplicationService._latest_actions(session, scope, [key], economic, knowledge).get(key)

    @staticmethod
    def _latest_actions(session, scope, keys, economic, knowledge):
        """Same latest-ID semantics, one bounded SQL query per page segment."""
        keys = sorted(set(keys))
        if not keys:
            return {}
        if len(keys) > 200:
            raise ValueError("attention action batch exceeds page contract")
        ranked = select(AttentionAction.id.label("action_id"),
            func.row_number().over(partition_by=AttentionAction.item_key,
                                   order_by=AttentionAction.id.desc()).label("rank")).where(
            AttentionAction.scope == scope, AttentionAction.item_key.in_(keys),
            AttentionAction.effective_at <= economic)
        if knowledge:
            ranked = ranked.where(AttentionAction.recorded_at <= knowledge,
                                    AttentionAction.created_at <= knowledge)
        ranked = ranked.subquery()
        rows = session.scalars(select(AttentionAction).join(ranked,
            AttentionAction.id == ranked.c.action_id).where(ranked.c.rank == 1).limit(len(keys))).all()
        return {row.item_key: row for row in rows}

    @staticmethod
    def _obligation_attention(due_day: int | None, as_of: date):
        if due_day is None:
            return "DUE_DAY_MISSING", None
        if type(due_day) is not int or not 1 <= due_day <= 31:
            return "INVALID_DUE_DAY", None
        for months_ahead in (0, 1):
            month = as_of.month + months_ahead
            year = as_of.year + (month - 1) // 12
            month = (month - 1) % 12 + 1
            if due_day > calendar.monthrange(year, month)[1]:
                return "DUE_DAY_NOT_IN_MONTH", None
            due = date(year, month, due_day)
            if as_of <= due <= as_of + timedelta(days=30):
                return "UPCOMING_DUE_DAY", due.isoformat()
        return None, None

    def act_on_attention(self, *, scope: str, item_key: str, action: str,
                         actor: str, reason: str, evidence_reference: str,
                         effective_at: str, recorded_at: str,
                         idempotency_key: str) -> dict:
        scope = _scope(scope)
        item_key = _key(item_key, "item_key")
        if action not in _ATTENTION_ACTION:
            raise ValueError("unsupported attention action")
        actor = _required(actor, "actor")
        reason = _required(reason, "reason")
        evidence_reference = _required(evidence_reference, "evidence_reference")
        effective = _instant(effective_at, "effective_at")
        recorded = _instant(recorded_at, "recorded_at")
        key = _key(idempotency_key, "idempotency_key")
        item_kind = ("insurance" if item_key.startswith("insurance-policy:") else
                     "liability" if item_key.startswith("liability:") else None)
        if item_kind is None:
            # Financial Truth contradictions require correction/reconciliation;
            # acknowledging them here must not masquerade as resolution.
            raise LookupError("attention item requires its authoritative workflow")
        try:
            object_id = int(item_key.split(":")[1])
        except (IndexError, ValueError) as exc:
            raise LookupError("attention item is unavailable") from exc
        with self.db.session() as session:
            prior = session.scalar(select(AttentionAction).where(
                AttentionAction.scope == scope,
                AttentionAction.idempotency_key == key).limit(1))
            if prior is not None:
                if (prior.item_key, prior.action, prior.actor, prior.reason,
                        prior.evidence_reference, prior.effective_at, prior.recorded_at) != (
                        item_key, action, actor, reason, evidence_reference,
                        effective, recorded):
                    raise ValueError("IDEMPOTENCY_CONFLICT")
                return {"id": prior.id, "item_key": item_key,
                        "action": action, "idempotent_replay": True}
            if item_kind == "insurance":
                valid = session.scalar(select(InsurancePolicyEvidence.id).where(
                    InsurancePolicyEvidence.id == object_id,
                    InsurancePolicyEvidence.scope == scope,
                    InsurancePolicyEvidence.effective_at <= effective,
                    InsurancePolicyEvidence.recorded_at <= recorded,
                    InsurancePolicyEvidence.evidence_quality != "VERIFIED_STATEMENT"
                ).limit(1))
            else:
                valid = session.scalar(select(LiabilityAccount.id).join(
                    Person, Person.id == LiabilityAccount.owner_id).where(
                    LiabilityAccount.id == object_id, Person.scope == scope).limit(1))
                match = re.fullmatch(r"liability:[1-9]\d*:(\d{4}-\d{2})", item_key)
                if match is None or match.group(1) != effective[:7]:
                    valid = None
                elif valid is not None:
                    liability = session.get(LiabilityAccount, object_id)
                    reason, _ = self._obligation_attention(
                        liability.due_day, date.fromisoformat(effective[:10]))
                    if reason is None:
                        valid = None
            if valid is None:
                raise LookupError("attention item is unavailable")
            row = AttentionAction(
                scope=scope, item_key=item_key, action=action, actor=actor,
                reason=reason, evidence_reference=evidence_reference,
                effective_at=effective, recorded_at=recorded,
                idempotency_key=key)
            session.add(row)
            session.flush()
            return {"id": row.id, "item_key": item_key,
                    "action": action, "idempotent_replay": False}

    def _evidence_page(self, model, scope, economic_as_of, knowledge_as_of,
                       limit, cursor, names) -> dict:
        _page(limit, cursor)
        scope = _scope(scope)
        economic = _cutoff(economic_as_of, "economic_as_of")
        knowledge = _cutoff(knowledge_as_of, "knowledge_as_of") if knowledge_as_of else None
        with self.db.session() as session:
            query = select(model).where(model.scope == scope, model.id > cursor,
                                        model.effective_at <= economic)
            if knowledge:
                query = query.where(model.recorded_at <= knowledge,
                                    model.created_at <= knowledge)
            rows = session.scalars(query.order_by(model.id).limit(limit + 1)).all()
            page = rows[:limit]
            return {"items": [_serialize(row, names) for row in page],
                    "next_cursor": page[-1].id if len(rows) > limit else None,
                    "scope": scope, "economic_as_of": economic_as_of,
                    "knowledge_as_of": knowledge_as_of}
