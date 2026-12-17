"""Isolated bounded read adapter around the SINGLE frozen truth implementation.

No financial calculation is duplicated or truncated. A sentinel row refuses
the whole projection, before any provider can run. The original DB is unchanged.
"""
from contextlib import contextmanager
from sqlalchemy import event
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

MAX_ROWS_PER_QUERY = 200
MAX_TOTAL_ROWS = 2000
MAX_QUERIES = 300


class ContextReadBudgetExceeded(RuntimeError):
    pass


class _ReadSession(Session):
    def scalar(self, statement, *args, **kwargs):
        # Session.scalar already means first column of first row. SQL LIMIT1
        # preserves that exact meaning and avoids fetching an anchor history.
        if isinstance(statement, Select):
            limit = statement._limit
            statement = statement.limit(1 if limit is None else min(limit, 1))
        return super().scalar(statement, *args, **kwargs)


class BoundedReadDatabase:
    def __init__(self, db):
        self.engine = db.engine

    @contextmanager
    def session(self):
        with _ReadSession(bind=self.engine, autoflush=False, expire_on_commit=False) as session:
            budget = {'rows': 0, 'queries': 0}

            @event.listens_for(session, 'before_flush')
            def no_flush(*args):
                raise ContextReadBudgetExceeded('Read context cannot mutate data')

            @event.listens_for(session, 'do_orm_execute', retval=True)
            def bounded(state):
                if not state.is_select or not isinstance(state.statement, Select):
                    raise ContextReadBudgetExceeded('Only bounded SELECT context reads allowed')
                budget['queries'] += 1
                if budget['queries'] > MAX_QUERIES:
                    raise ContextReadBudgetExceeded('Context query budget exceeded')
                statement = state.statement
                limit = statement._limit
                statement = statement.limit(MAX_ROWS_PER_QUERY + 1 if limit is None else
                                            min(limit, MAX_ROWS_PER_QUERY + 1))
                frozen = state.invoke_statement(statement).freeze()
                count = len(frozen.data)
                budget['rows'] += count
                if count > MAX_ROWS_PER_QUERY or budget['rows'] > MAX_TOTAL_ROWS:
                    raise ContextReadBudgetExceeded('Context row budget exceeded; projection refused, not truncated')
                return frozen()

            yield session
            if session.new or session.dirty or session.deleted:
                raise ContextReadBudgetExceeded('Context cannot change ORM state')
            # Session close rolls back the read transaction; never commits a write.
