"""Configuration boundaries: no credentials or PostgreSQL required."""
from pathlib import Path
import os
import traceback

import pytest
from backend.app.database.config import DatabaseConfigError, DatabaseSettings

URL = "postgresql+psycopg://stocktracker_app:FICTIONAL_TEST_ONLY@127.0.0.1:5432/stocktracker_v2"


def test_missing_database_configuration_is_clear_and_safe():
    with pytest.raises(DatabaseConfigError, match="DATABASE_URL"):
        DatabaseSettings.from_environment(environ={})


@pytest.mark.parametrize("url", [None, "", " ", "not-a-url", "sqlite:///test.db",
    "postgresql://user:secret@localhost/db", "postgresql+psycopg://localhost/db",
    "postgresql+psycopg://user@localhost/db", "postgresql+psycopg://user:pw@/db",
    "postgresql+psycopg://user:pw@localhost/", "postgresql+psycopg://user:pw@localhost:bad/db",
    "postgresql+psycopg://user:pw@localhost:0/db", URL+"?host=other",
    URL+"?password=bad", URL+"?sslmode=bad", URL+"?sslmode=require&sslmode=disable",
    URL+"#fragment", URL+"?options=-c%20log_statement=all"])
def test_invalid_settings_are_rejected_without_echoing_input(url):
    with pytest.raises(DatabaseConfigError) as caught:
        DatabaseSettings.from_url(url)
    rendered = "".join(traceback.format_exception(caught.value))
    assert "FICTIONAL_TEST_ONLY" not in rendered
    assert "user:secret" not in rendered
    if isinstance(url,str) and len(url)>20:
        assert url not in rendered


def test_settings_repr_never_includes_connection_details():
    settings = DatabaseSettings.from_url(URL)
    assert "FICTIONAL_TEST_ONLY" not in repr(settings)
    assert "stocktracker_app" not in repr(settings)
    assert settings.url.drivername == "postgresql+psycopg"


def test_url_accepts_encoded_password_ipv6_and_sslmode():
    settings = DatabaseSettings.from_url("postgresql+psycopg://app:fictional%40%3A%23@[::1]:5432/dev?sslmode=require")
    assert settings.url.password == "fictional@:#"
    assert settings.url.host == "::1"


def test_environment_overrides_explicit_dotenv_without_mutating_process(tmp_path):
    path = tmp_path / '.env'
    path.write_text('DATABASE_URL='+URL,encoding='utf-8')
    before = dict(os.environ)
    env_url = URL.replace('127.0.0.1','localhost')
    assert DatabaseSettings.from_environment(environ={'DATABASE_URL':env_url}, env_file=path).url.host == 'localhost'
    assert DatabaseSettings.from_environment(environ={}, env_file=path).url.host == '127.0.0.1'
    assert dict(os.environ) == before
    with pytest.raises(DatabaseConfigError):
        DatabaseSettings.from_environment(environ={'DATABASE_URL':''},env_file=path)


def test_dotenv_does_not_expand_inherited_variables(tmp_path,monkeypatch):
    monkeypatch.setenv('DAY4_SECRET','SHOULD_NOT_INTERPOLATE')
    path=tmp_path/'.env'
    path.write_text('DATABASE_URL='+URL.replace('FICTIONAL_TEST_ONLY','${DAY4_SECRET}'),encoding='utf-8')
    assert DatabaseSettings.from_environment(environ={},env_file=path).url.password == '${DAY4_SECRET}'


def test_dotenv_is_opt_in_and_unreadable_config_is_sanitized(tmp_path):
    with pytest.raises(DatabaseConfigError):
        DatabaseSettings.from_environment(environ={}, env_file=tmp_path/'absent.env')
    with pytest.raises(DatabaseConfigError) as caught:
        DatabaseSettings.from_environment(environ={},env_file=tmp_path)
    assert str(tmp_path) not in str(caught.value)
