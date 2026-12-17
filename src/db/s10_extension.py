"""Frozen additive SQLite operational extension; core schema remains 14."""
from __future__ import annotations


S10_EXTENSION_VERSION = 1

S10_SQLITE_DDL = (
    """CREATE TABLE IF NOT EXISTS household_relationship_evidence (
        id INTEGER PRIMARY KEY, scope TEXT NOT NULL, relation_key TEXT NOT NULL,
        person_id INTEGER NOT NULL REFERENCES persons(id),
        related_person_id INTEGER NOT NULL REFERENCES persons(id),
        relation_type TEXT NOT NULL, beneficiary INTEGER NOT NULL,
        source_reference TEXT NOT NULL, evidence_quality TEXT NOT NULL,
        effective_at TEXT NOT NULL, recorded_at TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE(scope, relation_key))""",
    """CREATE TABLE IF NOT EXISTS planning_goal_evidence (
        id INTEGER PRIMARY KEY, scope TEXT NOT NULL, goal_key TEXT NOT NULL,
        title TEXT NOT NULL, goal_type TEXT NOT NULL,
        person_id INTEGER NOT NULL REFERENCES persons(id),
        target_amount TEXT NOT NULL, target_date TEXT NOT NULL,
        currency TEXT NOT NULL, source_reference TEXT NOT NULL,
        evidence_quality TEXT NOT NULL, effective_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE(scope, goal_key))""",
    """CREATE TABLE IF NOT EXISTS budget_assumption_evidence (
        id INTEGER PRIMARY KEY, scope TEXT NOT NULL, budget_key TEXT NOT NULL,
        person_id INTEGER NOT NULL REFERENCES persons(id),
        category TEXT NOT NULL, flow_kind TEXT NOT NULL,
        monthly_amount TEXT NOT NULL, start_month TEXT NOT NULL,
        end_month TEXT NOT NULL, currency TEXT NOT NULL,
        source_reference TEXT NOT NULL, evidence_quality TEXT NOT NULL,
        effective_at TEXT NOT NULL, recorded_at TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE(scope, budget_key))""",
    """CREATE TABLE IF NOT EXISTS insurance_policy_evidence (
        id INTEGER PRIMARY KEY, scope TEXT NOT NULL, policy_key TEXT NOT NULL,
        insured_person_id INTEGER NOT NULL REFERENCES persons(id),
        beneficiary_person_id INTEGER REFERENCES persons(id),
        protection_type TEXT NOT NULL, provider TEXT NOT NULL,
        coverage_amount TEXT NOT NULL, annual_premium TEXT,
        currency TEXT NOT NULL, coverage_start TEXT NOT NULL,
        coverage_end TEXT, source_reference TEXT NOT NULL,
        evidence_quality TEXT NOT NULL, effective_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE(scope, policy_key))""",
    """CREATE TABLE IF NOT EXISTS attention_actions (
        id INTEGER PRIMARY KEY, scope TEXT NOT NULL, item_key TEXT NOT NULL,
        action TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL,
        evidence_reference TEXT NOT NULL, effective_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL, idempotency_key TEXT NOT NULL,
        created_at TEXT NOT NULL, UNIQUE(scope, idempotency_key))""",
    "CREATE INDEX IF NOT EXISTS ix_s10_relationship_scope_id "
    "ON household_relationship_evidence(scope, id)",
    "CREATE INDEX IF NOT EXISTS ix_s10_goal_scope_id ON planning_goal_evidence(scope, id)",
    "CREATE INDEX IF NOT EXISTS ix_s10_budget_scope_month_id "
    "ON budget_assumption_evidence(scope, start_month, id)",
    "CREATE INDEX IF NOT EXISTS ix_s10_policy_scope_id "
    "ON insurance_policy_evidence(scope, id)",
    "CREATE INDEX IF NOT EXISTS ix_s10_attention_scope_item_id "
    "ON attention_actions(scope, item_key, id)",
)


def migrate_s10_sqlite(connection) -> None:
    """Idempotent, transactional extension migration; never rewrites core facts."""
    connection.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS s10_extension_migrations (version INTEGER PRIMARY KEY)")
    for statement in S10_SQLITE_DDL:
        connection.exec_driver_sql(statement)
    for table in (
        "household_relationship_evidence", "planning_goal_evidence",
        "budget_assumption_evidence", "insurance_policy_evidence", "attention_actions",
    ):
        for operation in ("UPDATE", "DELETE"):
            connection.exec_driver_sql(
                f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} "
                f"BEFORE {operation} ON {table} BEGIN "
                "SELECT RAISE(ABORT, 'S10 operational evidence is append-only'); END"
            )
    connection.exec_driver_sql(
        "INSERT OR IGNORE INTO s10_extension_migrations(version) VALUES (1)")
