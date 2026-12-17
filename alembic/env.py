from __future__ import annotations

from logging.config import fileConfig
import os
from alembic import context
from sqlalchemy import engine_from_config, pool

from src.infrastructure.s06.models import S06Base
from src.models.entities import Base

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)
url = os.getenv("PWOS_DATABASE_URL")
url_file = os.getenv("PWOS_DATABASE_URL_FILE")
if not url and url_file:
    with open(url_file, encoding="utf-8") as handle:
        url = handle.read().strip()
if not url:
    raise RuntimeError(
        "PWOS_DATABASE_URL or PWOS_DATABASE_URL_FILE is required; "
        "migrations never guess a database"
    )
config.set_main_option("sqlalchemy.url", url)
target_metadata = [Base.metadata, S06Base.metadata]


def run_migrations_offline():
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True,
                      dialect_opts={"paramstyle": "named"}, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    connectable = engine_from_config(config.get_section(config.config_ini_section),
                                     prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata,
                          compare_type=True, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_offline() if context.is_offline_mode() else run_migrations_online()
