"""Frozen additive authentication DDL. Financial Schema 14 is unchanged.

Application rollback leaves these tables intact. This explicit operational
extension has its own version marker; the s10_0002 Alembic lineage and financial
Schema 14 are unchanged, so the prior binary can still pass readiness checks.
Invoke ONLY from an explicit deployment migration command, never a GET/startup.
"""
from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa

REVISION = 'password_auth_0001'
TABLES = {'password_identities', 'password_audit_events', 'password_auth_migrations'}


def _upgrade(op):
    op.create_table('password_identities',
        sa.Column('user_id', sa.Text, sa.ForeignKey('server_users.id'), primary_key=True),
        sa.Column('username', sa.Text, nullable=False, unique=True),
        sa.Column('password_hash', sa.Text, nullable=False),
        sa.Column('device_id', sa.Text, sa.ForeignKey('authorized_devices.id'), nullable=False, unique=True),
        sa.Column('active', sa.Boolean, nullable=False),
        sa.Column('created_at', sa.Text, nullable=False))
    op.create_table('password_audit_events',
        sa.Column('id', sa.Text, primary_key=True),
        sa.Column('user_id', sa.Text, sa.ForeignKey('server_users.id'), nullable=False),
        sa.Column('device_id', sa.Text, sa.ForeignKey('authorized_devices.id'), nullable=False),
        sa.Column('action', sa.Text, nullable=False),
        sa.Column('recorded_at', sa.Text, nullable=False))
    if op.get_bind().dialect.name == 'postgresql':
        op.execute("""CREATE FUNCTION password_audit_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'authentication audit is append-only'; END; $$""")
        op.execute('CREATE TRIGGER password_audit_immutable BEFORE UPDATE OR DELETE ON password_audit_events '
                   'FOR EACH ROW EXECUTE FUNCTION password_audit_immutable()')
    else:
        for action in ('UPDATE', 'DELETE'):
            op.execute(f"CREATE TRIGGER password_audit_no_{action.lower()} BEFORE {action} ON password_audit_events "
                       "BEGIN SELECT RAISE(ABORT, 'authentication audit is append-only'); END")
    op.create_table('password_auth_migrations', sa.Column('revision', sa.Text, primary_key=True))
    op.execute(sa.text('INSERT INTO password_auth_migrations(revision) VALUES (:revision)').bindparams(revision=REVISION))


def install(connection):
    """Caller owns a deployment transaction/backup; partial history fails closed."""
    if connection.dialect.name == 'postgresql':
        connection.execute(sa.text("SELECT pg_advisory_xact_lock(34360001)"))
    elif connection.dialect.name == 'sqlite':
        # Python sqlite legacy mode does not BEGIN for DDL. Make additive DDL
        # genuinely transactional; this branch must never reach PostgreSQL.
        if not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql('BEGIN IMMEDIATE')
    else:
        raise RuntimeError('Unsupported authentication migration dialect')
    tables = set(sa.inspect(connection).get_table_names())
    found = TABLES & tables
    if found:
        if found != TABLES or connection.execute(sa.text('SELECT revision FROM password_auth_migrations')).scalars().all() != [REVISION]:
            raise RuntimeError('Incomplete or incompatible password authentication migration')
        verify(connection)
        return 'ALREADY_APPLIED'
    if not {'server_users', 'authorized_devices', 'server_sessions'} <= tables:
        raise RuntimeError('Existing S06 authentication foundation required')
    _upgrade(Operations(MigrationContext.configure(connection)))
    verify(connection)
    return 'APPLIED'


def verify(connection):
    inspector = sa.inspect(connection)
    expected = {'password_identities': {'user_id', 'username', 'password_hash', 'device_id', 'active', 'created_at'},
                'password_audit_events': {'id', 'user_id', 'device_id', 'action', 'recorded_at'},
                'password_auth_migrations': {'revision'}}
    for name, columns in expected.items():
        actual = inspector.get_columns(name)
        if {c['name'] for c in actual} != columns or any(c['nullable'] for c in actual):
            raise RuntimeError('Authentication schema contract mismatch')
    if connection.execute(sa.text('SELECT revision FROM password_auth_migrations')).scalars().all() != [REVISION]:
        raise RuntimeError('Authentication migration version mismatch')
    for table in ('password_identities', 'password_audit_events'):
        keys = {(tuple(fk['constrained_columns']), fk['referred_table']) for fk in inspector.get_foreign_keys(table)}
        if not {(('user_id',), 'server_users'), (('device_id',), 'authorized_devices')} <= keys:
            raise RuntimeError('Authentication foreign key contract missing')
    unique = {tuple(row['column_names']) for row in inspector.get_unique_constraints('password_identities')}
    if not {('username',), ('device_id',)} <= unique:
        raise RuntimeError('Authentication uniqueness contract missing')
    if connection.dialect.name == 'postgresql':
        count = connection.execute(sa.text("SELECT count(*) FROM pg_trigger WHERE tgrelid='password_audit_events'::regclass AND tgname='password_audit_immutable' AND tgenabled='O'")).scalar_one()
        if count != 1:
            raise RuntimeError('Authentication audit protection missing')
    else:
        triggers = set(connection.execute(sa.text("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='password_audit_events'")).scalars())
        if not {'password_audit_no_update', 'password_audit_no_delete'} <= triggers:
            raise RuntimeError('Authentication audit protection missing')
