"""Private Operations-only SQLite driver. Never replace sys.modules['sqlite3'].

Preserve the existing stdlib exception contract for callers and frozen tests.
WAL requires the upstream corruption fix; absence/old versions fail closed.
"""
import sqlite3 as _standard
from pysqlite3 import dbapi2 as _native

if _native.sqlite_version_info<(3,51,3):
    raise RuntimeError('PATCHED_OPERATIONS_SQLITE_REQUIRED')

sqlite_version=_native.sqlite_version
sqlite_version_info=_native.sqlite_version_info
Row=_native.Row
Error=_standard.Error
OperationalError=_standard.OperationalError
IntegrityError=_standard.IntegrityError

def _call(function,*args,**kwargs):
    try:return function(*args,**kwargs)
    except _native.Error as original:
        kind=next((getattr(_standard,name) for name in (
            'InterfaceError','DataError','OperationalError','IntegrityError',
            'InternalError','ProgrammingError','NotSupportedError','DatabaseError')
            if isinstance(original,getattr(_native,name))),_standard.Error)
        converted=kind(str(original))
        for name in ('sqlite_errorcode','sqlite_errorname'):
            if hasattr(original,name):setattr(converted,name,getattr(original,name))
        raise converted from original

class Cursor:
    def __init__(self,cursor):self._cursor=cursor
    def __getattr__(self,name):return getattr(self._cursor,name)
    def fetchone(self):return _call(self._cursor.fetchone)
    def fetchall(self):return _call(self._cursor.fetchall)
    def fetchmany(self,*args):return _call(self._cursor.fetchmany,*args)
    def __iter__(self):return self
    def __next__(self):return _call(next,self._cursor)

class Connection:
    def __init__(self,connection):self._connection=connection
    def __getattr__(self,name):return getattr(self._connection,name)
    @property
    def row_factory(self):return self._connection.row_factory
    @row_factory.setter
    def row_factory(self,value):self._connection.row_factory=value
    def execute(self,*args,**kwargs):return Cursor(_call(self._connection.execute,*args,**kwargs))
    def executemany(self,*args,**kwargs):return Cursor(_call(self._connection.executemany,*args,**kwargs))
    def executescript(self,*args,**kwargs):return Cursor(_call(self._connection.executescript,*args,**kwargs))
    def commit(self):return _call(self._connection.commit)
    def rollback(self):return _call(self._connection.rollback)
    def close(self):return _call(self._connection.close)
    def backup(self,target,*args,**kwargs):
        if not isinstance(target,Connection):raise TypeError('OPERATIONS_PRIVATE_BACKUP_CONNECTION_REQUIRED')
        return _call(self._connection.backup,target._connection,*args,**kwargs)

def connect(*args,**kwargs):return Connection(_call(_native.connect,*args,**kwargs))
