"""S06 explicit, hash-bound PostgreSQL schema and infrastructure bootstrap."""
import hashlib
import json
from pathlib import Path

from alembic import op

revision = "s06_0001"
down_revision = None
branch_labels = None
depends_on = None
SCHEMA_SNAPSHOT = Path(__file__).with_name("s06_0001_schema.json")
SCHEMA_SNAPSHOT_SHA256 = "0ADB488F4D471B96E8D06F5BD8388BAD9AF903CCD4DD597358DD293E1A1BFBAB"


def _frozen_schema_statements():
    raw = SCHEMA_SNAPSHOT.read_bytes()
    actual = hashlib.sha256(raw).hexdigest().upper()
    if actual != SCHEMA_SNAPSHOT_SHA256:
        raise RuntimeError("s06_0001 frozen schema snapshot digest mismatch")
    payload = json.loads(raw.decode("utf-8"))
    if payload.get("core_schema") != 14 or payload.get("infrastructure_revision") != revision:
        raise RuntimeError("s06_0001 frozen schema snapshot identity mismatch")
    return payload["statements"]


def upgrade():
    bind = op.get_bind()
    # No runtime metadata reflection/generation is permitted. The revision
    # executes the reviewed, hash-bound PostgreSQL DDL snapshot verbatim.
    for statement in _frozen_schema_statements():
        op.execute(statement)
    if bind.dialect.name == "postgresql":
        # Mirror the frozen SQLite append-only boundary at the PostgreSQL
        # database layer. Application checks alone are not sufficient.
        op.execute("""
            CREATE OR REPLACE FUNCTION pwos_reject_historical_mutation()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              RAISE EXCEPTION 'PWOS historical financial facts are append-only';
            END; $$
        """)
        immutable = (
            "journal_entries", "journal_lines", "core_revisions",
            "decision_records", "decision_events", "market_evidence",
            "portfolio_valuations", "instrument_identity_evidence",
            "instrument_identity_resolutions", "fixed_asset_valuations",
            "portfolio_snapshot_evidence", "correction_proposals",
            "correction_events", "correction_memory",
            "statement_source_evidence", "raw_event_evidence",
            "balance_anchors", "source_reconciliation_bridges",
            "portfolio_snapshot_import_events", "receivable_settlements",
            "payable_settlements",
        )
        for table in immutable:
            op.execute(f"""
                DROP TRIGGER IF EXISTS {table}_pwos_append_only ON {table};
                CREATE TRIGGER {table}_pwos_append_only
                BEFORE UPDATE OR DELETE ON {table}
                FOR EACH ROW EXECUTE FUNCTION pwos_reject_historical_mutation()
            """)

        op.execute("""
            CREATE OR REPLACE FUNCTION pwos_require_bitemporal_insert()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF NEW.effective_at IS NULL OR NEW.effective_at = '' OR
                 NEW.recorded_at IS NULL OR NEW.recorded_at = '' THEN
                RAISE EXCEPTION 'explicit effective_at and recorded_at required';
              END IF;
              RETURN NEW;
            END; $$
        """)
        for table in ("canonical_transactions", "receivable_settlements", "payable_settlements"):
            op.execute(f"""
                DROP TRIGGER IF EXISTS {table}_pwos_require_bitemporal ON {table};
                CREATE TRIGGER {table}_pwos_require_bitemporal
                BEFORE INSERT ON {table}
                FOR EACH ROW EXECUTE FUNCTION pwos_require_bitemporal_insert()
            """)


def downgrade():
    # Financial history is never dropped by an infrastructure downgrade.
    bind = op.get_bind()
    for table in (
        "operational_events", "scheduler_leases", "outbox_consumptions",
        "transactional_outbox", "auth_attempts", "server_sessions",
        "authorized_devices", "server_users", "household_scope_bindings",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
