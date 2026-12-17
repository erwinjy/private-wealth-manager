"""Bounded operational person selector, not a historical financial projection.

Uses the existing Person and household binding; no new truth/model/store.
Identity is passed from authenticated middleware, never from client input.
"""
from sqlalchemy import select
from src.models.entities import Person
from src.infrastructure.s06.models import HouseholdScopeBinding


class ClientPeopleService:
    def __init__(self, db):
        self.db = db

    def people(self, *, identity, limit=50, cursor=0):
        if (not isinstance(identity, dict) or not identity.get("household_id")
                or not identity.get("financial_scope")):
            raise LookupError("authenticated household required")
        if type(limit) is not int or not 1 <= limit <= 50 or type(cursor) is not int or cursor < 0:
            raise ValueError("bounded page requires limit 1..50 and a nonnegative cursor")
        scope = identity["financial_scope"]
        with self.db.session() as session:
            binding = session.scalar(select(HouseholdScopeBinding.financial_scope).where(
                HouseholdScopeBinding.household_id == identity["household_id"]).limit(1))
            if binding != scope:
                raise LookupError("household binding is unavailable")
            # Projection-only, keyset paging in SQL; never loads entire ORM objects.
            rows = session.execute(select(Person.id, Person.code, Person.display_name).where(
                Person.scope == scope, Person.active.is_(True), Person.id > cursor
            ).order_by(Person.id).limit(limit + 1)).all()
            return {"items": [{"id": row.id, "code": row.code,
                               "display_name": row.display_name} for row in rows[:limit]],
                    "next_cursor": rows[limit-1].id if len(rows) > limit else None,
                    "semantics": "CURRENT_OPERATIONAL_SELECTOR_NOT_FINANCIAL_TRUTH"}
