"""Reject inherited libpq routing before engine construction or credential use."""
import importlib

import pytest
from fastapi.testclient import TestClient

from backend.app.database import session as database_session
from backend.app.database.config import DatabaseConfigError, DatabaseSettings
from backend.tests.test_operations import fictional_environment

ROUTING = ('PGHOSTADDR', 'PGHOST', 'PGPORT', 'PGSERVICE', 'PGSERVICEFILE', 'PGSYSCONFDIR')


@pytest.fixture
def isolated_environment(monkeypatch):
    for key in ROUTING:
        monkeypatch.delenv(key, raising=False)
    for key, value in fictional_environment().items():
        monkeypatch.setenv(key, value)


def intercept_engine(monkeypatch):
    reached = []

    def forbidden(*args, **kwargs):
        reached.append(True)
        raise RuntimeError('FICTIONAL_ENGINE_BOUNDARY_INTERCEPTED')

    # Intercept before even constructing SQLAlchemy's lazy engine. No database,
    # DNS, socket or wrong-target authentication can occur during this probe.
    monkeypatch.setattr(database_session, 'create_engine', forbidden)
    return reached


@pytest.mark.parametrize('key', ROUTING)
def test_engine_rejects_routing_environment_before_construction(isolated_environment, monkeypatch, key):
    settings = DatabaseSettings.from_url(fictional_environment()['TEST_DATABASE_URL'])
    reached = intercept_engine(monkeypatch)
    monkeypatch.setenv(key, 'FICTIONAL_ROUTING_OVERRIDE_DO_NOT_PRINT')
    with pytest.raises(DatabaseConfigError) as caught:
        database_session.build_engine(settings)
    assert not reached, 'Unapproved routing reached engine construction.'
    assert 'FICTIONAL_ROUTING_OVERRIDE' not in str(caught.value)


@pytest.mark.parametrize('key', ROUTING)
@pytest.mark.parametrize('entry', ['scheduler', 'observation', 'email', 'delivery', 'migration', 'diagnostic', 'http'])
def test_existing_entry_points_fail_before_engine_or_network(isolated_environment, monkeypatch, capsys, key, entry):
    reached = intercept_engine(monkeypatch)
    monkeypatch.setenv(key, 'FICTIONAL_ROUTING_OVERRIDE_DO_NOT_PRINT')
    calls = {
        'scheduler': ('backend.app.scheduler.worker', ['--target', 'test', '--once']),
        'observation': ('backend.app.observations.check', ['--target', 'test', '--product-id', 'SIM-COMET-BEACON']),
        'email': ('backend.app.email_delivery.cli', ['--target', 'test', '--mode', 'local-sink', '--confirm-fictional-test-data']),
        'delivery': ('backend.app.notification_delivery.cli', ['inspect', '--target', 'test', '--mode', 'local-sink', '--confirm-fictional-test-data']),
        'migration': ('backend.app.database.migrations', ['status', '--target', 'test']),
    }
    if entry == 'http':
        from backend.app.main import create_app
        with TestClient(create_app()) as client:
            response = client.get('/api/settings', headers={'Authorization': 'Bearer ' + 'A' * 43})
        assert response.status_code == 503 and response.json() == {'detail': 'Authentication service unavailable.'}
        assert 'FICTIONAL_ROUTING_OVERRIDE' not in response.text
    elif entry == 'diagnostic':
        from backend.app.database.check import main
        assert main() == 1
    else:
        module, args = calls[entry]
        assert importlib.import_module(module).main(args) == 1
    assert not reached, 'An existing entry point reached engine construction with unapproved routing.'
    output = capsys.readouterr()
    assert 'FICTIONAL_ROUTING_OVERRIDE' not in output.out + output.err
    assert 'Traceback' not in output.out + output.err


def test_empty_routing_variables_preserve_legitimate_lazy_local_settings(isolated_environment, monkeypatch):
    import psycopg

    def forbidden(*args, **kwargs):
        pytest.fail('Constructing a local engine must remain lazy.', pytrace=False)

    monkeypatch.setattr(psycopg, 'connect', forbidden)
    for key in ROUTING:
        monkeypatch.setenv(key, '')
    engine = database_session.build_engine(DatabaseSettings.from_url(fictional_environment()['TEST_DATABASE_URL']))
    engine.dispose()
