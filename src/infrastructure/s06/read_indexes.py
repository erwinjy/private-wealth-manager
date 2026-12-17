"""Explicit, additive OA read-index installation; never run by a GET request.

Physical indexes only. Schema-14 tables, financial constraints, data, Alembic
lineage and accounting behavior are unchanged. Existing historical migrations
remain immutable. Run after the existing migration on a backed-up database.
"""
import argparse
import json
import os
from sqlalchemy import create_engine, text

READ_INDEXES = {
    "ix_oa_source_scope_economic_position":
        "transaction_sources (scope, (COALESCE(transaction_id, -id)), id)",
    "ix_oa_source_scope_cursor": "transaction_sources (scope, id)",
    "ix_oa_relation_kind_transaction": "fund_flow_relations (relation_type, transaction_id)",
    "ix_oa_valuation_asset_day_id": "fixed_asset_valuations (asset_id, valuation_as_of, id)",
}


def install_read_indexes(engine):
    if engine.dialect.name not in {"postgresql", "sqlite"}:
        raise ValueError("unsupported read-index database dialect")
    with engine.begin() as connection:
        for name, target in READ_INDEXES.items():
            connection.execute(text(f"CREATE INDEX IF NOT EXISTS {name} ON {target}"))
    return {"status": "INSTALLED_OR_ALREADY_PRESENT", "indexes": sorted(READ_INDEXES),
            "financial_schema": 14, "data_mutation": False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url-env", default="PWOS_DATABASE_URL")
    args=parser.parse_args()
    url=os.environ.get(args.database_url_env)
    if not url:
        raise ValueError("explicit database URL environment variable required")
    engine=create_engine(url, hide_parameters=True)
    try:
        print(json.dumps(install_read_indexes(engine)))
    finally:
        engine.dispose()


if __name__=="__main__":main()
