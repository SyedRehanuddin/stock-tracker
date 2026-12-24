"""Real sessions where possible; doubles only at connection/driver boundaries."""
from contextlib import contextmanager
import logging
import traceback
from unittest.mock import Mock

import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from backend.app.database.config import DatabaseSettings
from backend.app.database.session import (
    DatabaseOperationError, build_engine, build_session_factory, session_scope,
)
from backend.app.database import check
from backend.tests.test_database_config import URL


def db_error():
    return OperationalError('SQL with FICTIONAL_TEST_ONLY', {}, RuntimeError('FICTIONAL_TEST_ONLY'))


def test_engine_and_session_factory_are_lazy(monkeypatch):
    import psycopg
    def denied(*args,**kwargs):
        raise AssertionError('Unexpected connection')
    monkeypatch.setattr(psycopg,'connect',denied)
    engine=build_engine(DatabaseSettings.from_url(URL))
    try:
        assert engine.hide_parameters and not engine.echo
        with build_session_factory(engine)() as session:
            assert session.get_bind() is engine
    finally:
        engine.dispose()


def test_session_scope_commits_real_unbound_session_and_closes():
    session=Session()
    events=[]
    event.listen(session,'after_commit',lambda s:events.append('commit'))
    with session_scope(lambda:session) as returned:
        assert returned is session
        session.begin()
    assert events == ['commit']
    assert not session.in_transaction()


def test_session_scope_rolls_back_domain_failure():
    session=Session()
    events=[]
    event.listen(session,'after_rollback',lambda s:events.append('rollback'))
    with pytest.raises(ValueError,match='domain failure'):
        with session_scope(lambda:session):
            session.begin()
            raise ValueError('domain failure')
    assert events == ['rollback']
    assert not session.in_transaction()


@pytest.mark.parametrize('phase',['execute','commit','rollback','close','factory'])
def test_database_failures_are_sanitized_and_session_is_closed(phase,caplog):
    calls=[]
    class DriverSession:
        def commit(self):
            calls.append('commit')
            if phase=='commit': raise db_error()
        def rollback(self):
            calls.append('rollback')
            if phase=='rollback': raise db_error()
        def close(self):
            calls.append('close')
            if phase=='close': raise db_error()
    def factory():
        if phase=='factory': raise db_error()
        return DriverSession()
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(DatabaseOperationError) as caught:
            with session_scope(factory):
                if phase in ('execute','rollback'): raise db_error()
    assert 'FICTIONAL_TEST_ONLY' not in ''.join(traceback.format_exception(caught.value))
    assert 'FICTIONAL_TEST_ONLY' not in caplog.text
    if phase!='factory': assert calls[-1]=='close'
    if phase in ('execute','commit','rollback'): assert 'rollback' in calls
    if phase=='rollback': assert 'was rolled back' not in str(caught.value)


def test_connection_checker_runs_only_select_one_and_closes(monkeypatch,capsys):
    calls=[]
    class Connection:
        def __enter__(self): calls.append('enter'); return self
        def __exit__(self,*args): calls.append('close')
        def scalar(self,statement):
            assert str(statement)=='SELECT 1'
            calls.append('select'); return 1
    class Engine:
        def connect(self): return Connection()
        def dispose(self): calls.append('dispose')
    monkeypatch.setattr(check,'build_engine',lambda settings:Engine())
    assert check.run(DatabaseSettings.from_url(URL)) == 0
    assert calls==['enter','select','close','dispose']
    assert 'successful' in capsys.readouterr().out.lower()


@pytest.mark.parametrize('phase',['engine','connect','query','dispose','wrong-result'])
def test_connection_checker_sanitizes_failure_and_disposes(phase,monkeypatch,capsys):
    disposed=[]
    class Connection:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def scalar(self,statement):
            if phase=='query': raise db_error()
            return 0 if phase=='wrong-result' else 1
    class Engine:
        def connect(self):
            if phase=='connect': raise db_error()
            return Connection()
        def dispose(self):
            disposed.append(True)
            if phase=='dispose': raise db_error()
    def builder(settings):
        if phase=='engine': raise db_error()
        return Engine()
    monkeypatch.setattr(check,'build_engine',builder)
    assert check.run(DatabaseSettings.from_url(URL)) == 1
    output=capsys.readouterr()
    assert 'FICTIONAL_TEST_ONLY' not in output.out+output.err
    assert 'failed' in output.err.lower()
    assert disposed == ([] if phase=='engine' else [True])


def test_cli_handles_missing_configuration_without_traceback(monkeypatch,capsys):
    monkeypatch.setattr(check.DatabaseSettings,'from_environment',Mock(side_effect=ValueError('FICTIONAL_TEST_ONLY')))
    assert check.main() == 1
    output=capsys.readouterr()
    assert 'FICTIONAL_TEST_ONLY' not in output.err
    assert 'Traceback' not in output.err


def test_local_diagnostic_refuses_nonlocal_hosts(monkeypatch,capsys):
    monkeypatch.setattr(check,'build_engine',lambda settings:pytest.fail('Must not connect externally'))
    assert check.run(DatabaseSettings.from_url(URL.replace('127.0.0.1','example.invalid'))) == 1
    assert 'local' in capsys.readouterr().err.lower()


def test_real_sqlalchemy_driver_failure_is_redacted_at_transaction_boundary(monkeypatch):
    import psycopg
    def failing_connect(*args,**kwargs):
        raise psycopg.OperationalError('FICTIONAL_TEST_ONLY in driver failure')
    monkeypatch.setattr(psycopg,'connect',failing_connect)
    engine=build_engine(DatabaseSettings.from_url(URL))
    try:
        with pytest.raises(DatabaseOperationError) as caught:
            with session_scope(build_session_factory(engine)) as session:
                session.connection()
        assert 'FICTIONAL_TEST_ONLY' not in ''.join(traceback.format_exception(caught.value))
    finally:
        engine.dispose()


def test_real_driver_error_never_reaches_debug_pool_logs(monkeypatch,caplog):
    import psycopg
    def failing_connect(*args,**kwargs):
        raise psycopg.OperationalError('FICTIONAL_LOG_SECRET in driver failure')
    monkeypatch.setattr(psycopg,'connect',failing_connect)
    engine=build_engine(DatabaseSettings.from_url(URL))
    try:
        with caplog.at_level(logging.DEBUG,logger='sqlalchemy'):
            with pytest.raises(DatabaseOperationError):
                with session_scope(build_session_factory(engine)) as session:
                    session.connection()
        assert 'FICTIONAL_LOG_SECRET' not in caplog.text
    finally:
        engine.dispose()


def test_pool_cleanup_exception_tracebacks_are_redacted(caplog):
    engine=build_engine(DatabaseSettings.from_url(URL))
    try:
        with caplog.at_level(logging.DEBUG,logger='sqlalchemy'):
            try:
                raise RuntimeError('FICTIONAL_CLEANUP_SECRET')
            except RuntimeError:
                engine.pool.logger.error('Driver cleanup failed: %s','FICTIONAL_CLEANUP_SECRET',exc_info=True)
        assert 'FICTIONAL_CLEANUP_SECRET' not in caplog.text
        assert 'Traceback' not in caplog.text
    finally:
        engine.dispose()
