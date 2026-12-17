"""Join the existing audited atomic contract without changing database/core code."""
from contextlib import contextmanager

@contextmanager
def confirmed_transaction(db):
    with db.atomic() as session:
        acquired = False
        if session.get_bind().dialect.name == 'sqlite' and not session.info.get('pwm_atomic'):
            # ServerDatabase review mode has a deferred session. Acquire its
            # real write reservation before any reads/writes, then communicate
            # that existing reservation to GeneralLedger's established guard.
            # PostgreSQL never receives SQLite transaction statements.
            session.connection().exec_driver_sql('BEGIN IMMEDIATE')
            session.info['pwm_atomic'] = True
            acquired = True
        try:
            yield session
        finally:
            if acquired:
                session.info.pop('pwm_atomic', None)
