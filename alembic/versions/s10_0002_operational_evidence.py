"""S10 additive operational evidence; frozen financial Schema 14 is untouched."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "s10_0002"
down_revision = "s06_0001"
branch_labels = None
depends_on = None


def _identity_columns(key: str):
    return (
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("scope", sa.Text, nullable=False),
        sa.Column(key, sa.Text, nullable=False),
        sa.Column("source_reference", sa.Text, nullable=False),
        sa.Column("evidence_quality", sa.Text, nullable=False),
        sa.Column("effective_at", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.Column("created_at", sa.Text, nullable=False),
        sa.UniqueConstraint("scope", key),
    )


def upgrade():
    dialect = op.get_bind().dialect.name
    money = sa.Numeric(38, 12, asdecimal=True) if dialect == "postgresql" else sa.Text
    op.create_table(
        "household_relationship_evidence",
        *_identity_columns("relation_key"),
        sa.Column("person_id", sa.Integer, sa.ForeignKey("persons.id"), nullable=False),
        sa.Column("related_person_id", sa.Integer, sa.ForeignKey("persons.id"), nullable=False),
        sa.Column("relation_type", sa.Text, nullable=False),
        sa.Column("beneficiary", sa.Boolean, nullable=False),
    )
    op.create_table(
        "planning_goal_evidence",
        *_identity_columns("goal_key"),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("goal_type", sa.Text, nullable=False),
        sa.Column("person_id", sa.Integer, sa.ForeignKey("persons.id"), nullable=False),
        sa.Column("target_amount", money, nullable=False),
        sa.Column("target_date", sa.Text, nullable=False),
        sa.Column("currency", sa.Text, nullable=False),
    )
    op.create_table(
        "budget_assumption_evidence",
        *_identity_columns("budget_key"),
        sa.Column("person_id", sa.Integer, sa.ForeignKey("persons.id"), nullable=False),
        sa.Column("category", sa.Text, nullable=False),
        sa.Column("flow_kind", sa.Text, nullable=False),
        sa.Column("monthly_amount", money, nullable=False),
        sa.Column("start_month", sa.Text, nullable=False),
        sa.Column("end_month", sa.Text, nullable=False),
        sa.Column("currency", sa.Text, nullable=False),
    )
    op.create_table(
        "insurance_policy_evidence",
        *_identity_columns("policy_key"),
        sa.Column("insured_person_id", sa.Integer, sa.ForeignKey("persons.id"), nullable=False),
        sa.Column("beneficiary_person_id", sa.Integer,
                  sa.ForeignKey("persons.id"), nullable=True),
        sa.Column("protection_type", sa.Text, nullable=False),
        sa.Column("provider", sa.Text, nullable=False),
        sa.Column("coverage_amount", money, nullable=False),
        sa.Column("annual_premium", money, nullable=True),
        sa.Column("currency", sa.Text, nullable=False),
        sa.Column("coverage_start", sa.Text, nullable=False),
        sa.Column("coverage_end", sa.Text, nullable=True),
    )
    op.create_table(
        "attention_actions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("scope", sa.Text, nullable=False),
        sa.Column("item_key", sa.Text, nullable=False),
        sa.Column("action", sa.Text, nullable=False),
        sa.Column("actor", sa.Text, nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("evidence_reference", sa.Text, nullable=False),
        sa.Column("effective_at", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.Column("idempotency_key", sa.Text, nullable=False),
        sa.Column("created_at", sa.Text, nullable=False),
        sa.UniqueConstraint("scope", "idempotency_key"),
    )
    op.create_index("ix_s10_relationship_scope_id", "household_relationship_evidence",
                    ["scope", "id"])
    op.create_index("ix_s10_goal_scope_id", "planning_goal_evidence", ["scope", "id"])
    op.create_index("ix_s10_budget_scope_month_id", "budget_assumption_evidence",
                    ["scope", "start_month", "id"])
    op.create_index("ix_s10_policy_scope_id", "insurance_policy_evidence", ["scope", "id"])
    op.create_index("ix_s10_attention_scope_item_id", "attention_actions",
                    ["scope", "item_key", "id"])
    op.create_table("s10_extension_migrations",
                    sa.Column("version", sa.Integer, primary_key=True))
    op.execute("INSERT INTO s10_extension_migrations(version) VALUES (1)")

    immutable = (
        "household_relationship_evidence", "planning_goal_evidence",
        "budget_assumption_evidence", "insurance_policy_evidence", "attention_actions",
    )
    if dialect == "postgresql":
        op.execute("""CREATE FUNCTION pwos_reject_s10_mutation() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
            RAISE EXCEPTION 'S10 operational evidence is append-only';
            END; $$""")
        for table in immutable:
            op.execute(f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE "
                       f"ON {table} FOR EACH ROW EXECUTE FUNCTION pwos_reject_s10_mutation()")
    elif dialect == "sqlite":
        for table in immutable:
            for operation in ("UPDATE", "DELETE"):
                op.execute(f"CREATE TRIGGER {table}_no_{operation.lower()} "
                           f"BEFORE {operation} ON {table} BEGIN "
                           "SELECT RAISE(ABORT, 'S10 operational evidence is append-only'); END")
    else:
        raise RuntimeError("S10 migration supports only PostgreSQL or SQLite")


def downgrade():
    raise RuntimeError("S10 evidence is append-only; destructive downgrade is prohibited")
