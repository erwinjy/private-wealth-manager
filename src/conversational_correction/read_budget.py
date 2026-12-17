"""Bound legacy command reads without replacing its atomic session semantics."""
from contextlib import contextmanager
from contextvars import ContextVar
from sqlalchemy import event
from sqlalchemy.sql import Select

class CommandReadBudgetExceeded(RuntimeError): pass

class BoundedCommandDatabase:
    def __init__(self, db):
        self.db=db; self.engine=db.engine
        self.active=ContextVar(f's13_read_budget_{id(self)}',default=None)

    @contextmanager
    def request(self):
        existing=self.active.get()
        if existing is not None:
            yield;return
        token=self.active.set({'rows':0,'queries':0})
        try: yield
        finally:self.active.reset(token)

    @contextmanager
    def _guard(self, session):
        budget=self.active.get()
        if budget is None: raise CommandReadBudgetExceeded('Explicit request budget required')
        marker=f's13_guard_{id(self)}'
        if session.info.get(marker): yield session;return
        session.info[marker]=True
        def bounded(state):
            if not state.is_select or not isinstance(state.statement,Select):
                raise CommandReadBudgetExceeded('Unexpected non-SELECT command query')
            budget['queries']+=1
            if budget['queries']>300:raise CommandReadBudgetExceeded('Command query budget exceeded')
            statement=state.statement;limit=statement._limit
            frozen=state.invoke_statement(statement.limit(201 if limit is None else min(limit,201))).freeze()
            count=len(frozen.data);budget['rows']+=count
            if count>200 or budget['rows']>4000:raise CommandReadBudgetExceeded('Command history too large; review required, never truncated')
            return frozen()
        event.listen(session,'do_orm_execute',bounded,retval=True)
        try:yield session
        finally:
            event.remove(session,'do_orm_execute',bounded);session.info.pop(marker,None)

    @contextmanager
    def session(self):
        with self.db.session() as session:
            with self._guard(session):yield session

    @contextmanager
    def atomic(self):
        with self.db.atomic() as session:
            # ServerDatabase supports PG transactions; the frozen standalone
            # core uses pwm_atomic to avoid a SECOND SQLite BEGIN. Establish
            # the local SQLite lock before any query/write and mark ONLY this
            # existing shared session. PostgreSQL never receives SQLite SQL.
            already=session.info.get('pwm_atomic')
            if self.engine.dialect.name=='sqlite' and not already:
                session.connection().exec_driver_sql('BEGIN IMMEDIATE')
                session.info['pwm_atomic']=True
            try:
                with self._guard(session):yield session
            finally:
                if self.engine.dialect.name=='sqlite' and not already:session.info.pop('pwm_atomic',None)
