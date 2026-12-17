"""Explicit additive operational extension; no Base.metadata or core revision edits."""
from sqlalchemy import inspect,text

SQLITE_DDL='''CREATE TABLE IF NOT EXISTS s14_learning_events (
 id INTEGER PRIMARY KEY, scope TEXT NOT NULL, owner TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('OBSERVE','CANDIDATE','EVALUATION','PROMOTE','DISABLE','EXPLICIT')),
 preference_key TEXT NOT NULL, preference_value TEXT NOT NULL,
 parent_id INTEGER REFERENCES s14_learning_events(id),
 observation_identity TEXT, source_reference TEXT NOT NULL,
 effective_at TEXT NOT NULL, recorded_at TEXT NOT NULL, created_at TEXT NOT NULL,
 idempotency_key TEXT NOT NULL, request_hash TEXT NOT NULL, payload_json TEXT NOT NULL,
 UNIQUE(scope,owner,idempotency_key), UNIQUE(scope,owner,observation_identity))'''
POSTGRES_DDL=SQLITE_DDL.replace('id INTEGER PRIMARY KEY','id BIGSERIAL PRIMARY KEY').replace('parent_id INTEGER','parent_id BIGINT')
INDEXES=(
 'CREATE INDEX IF NOT EXISTS ix_s14_owner_key_time ON s14_learning_events(scope,owner,preference_key,recorded_at,effective_at,id)',
 'CREATE INDEX IF NOT EXISTS ix_s14_owner_kind ON s14_learning_events(scope,owner,kind,id)',
)

def migrate(connection):
    dialect=connection.dialect.name
    if dialect not in {'sqlite','postgresql'}:raise RuntimeError('Unsupported learning database')
    # SQLite's driver does not begin transactions for DDL by itself. Keep
    # this explicit migration atomic without changing shared DB behavior.
    if dialect=='sqlite' and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql('BEGIN IMMEDIATE')
    connection.exec_driver_sql(SQLITE_DDL if dialect=='sqlite' else POSTGRES_DDL)
    for statement in INDEXES:connection.exec_driver_sql(statement)
    if dialect=='sqlite':
        for op in ('UPDATE','DELETE'):
            connection.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS s14_no_{op.lower()} BEFORE {op} ON s14_learning_events BEGIN SELECT RAISE(ABORT,'S14 learning is append-only'); END")
    else:
        connection.exec_driver_sql("""CREATE OR REPLACE FUNCTION s14_refuse_learning_mutation() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'S14 learning is append-only'; END; $$""")
        for op in ('UPDATE','DELETE'):
            name='s14_no_'+op.lower()
            present=connection.execute(text('SELECT 1 FROM pg_trigger WHERE tgname=:name AND tgrelid=\'s14_learning_events\'::regclass'),{'name':name}).scalar()
            if not present:connection.exec_driver_sql(f'CREATE TRIGGER {name} BEFORE {op} ON s14_learning_events FOR EACH ROW EXECUTE FUNCTION s14_refuse_learning_mutation()')
    connection.exec_driver_sql('CREATE TABLE IF NOT EXISTS s14_extension_migrations(version INTEGER PRIMARY KEY)')
    connection.exec_driver_sql('INSERT INTO s14_extension_migrations(version) VALUES (1) ON CONFLICT(version) DO NOTHING')

def require_migrated(engine):
    if 's14_learning_events' not in inspect(engine).get_table_names():raise RuntimeError('Explicit S14 operational migration required')
    with engine.connect() as c:
        if c.execute(text('SELECT version FROM s14_extension_migrations WHERE version=1')).scalar()!=1:raise RuntimeError('S14 migration incomplete')

# Invoke only as an explicit deployment command in engine.begin(); never GET/init.
# Rollback contract: disable learned behavior and keep all append-only history.
