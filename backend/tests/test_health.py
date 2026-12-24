"""Exercise the real ASGI app without external services."""

import importlib
import os
from pathlib import Path
import subprocess
import sys
import textwrap

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest


@pytest.fixture
def client():
    app = importlib.import_module("backend.app.main").app
    with TestClient(app) as test_client:
        yield test_client


def test_application_imports():
    module = importlib.import_module("backend.app.main")
    assert isinstance(module.app, FastAPI)
    assert module.app.title == "StockTracker V2"


def test_health_returns_success(client):
    assert client.get("/health").status_code == 200


def test_health_returns_expected_json(client):
    response = client.get("/health")
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"status": "ok", "app": "StockTracker V2"}


def test_unknown_route_returns_404(client):
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_unsupported_health_method_returns_405(client):
    assert client.post("/health").status_code == 405


def test_startup_and_health_without_credentials_or_external_services():
    # A fresh process prevents cached imports from concealing startup work.
    # Removing all application configuration also excludes inherited credentials.
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"}
    }
    code = textwrap.dedent("""\
        import ipaddress
        import socket
        import sys
        from unittest.mock import patch

        original_connect = socket.socket.connect

        def local_connect(sock, address):
            # Windows event loops can require a loopback socket pair.
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                if not ipaddress.ip_address(address[0]).is_loopback:
                    raise AssertionError("External network access attempted")
            return original_connect(sock, address)

        def deny_connection(*args, **kwargs):
            raise AssertionError("Network service connection attempted")

        with patch("socket.create_connection", deny_connection), \\
             patch.object(socket.socket, "connect", local_connect):
            from backend.app.main import app
            from fastapi.testclient import TestClient

            with TestClient(app) as client:
                response = client.get("/health")
                assert response.status_code == 200
                assert response.json() == {"status": "ok", "app": "StockTracker V2"}

        assert not {"redis", "psycopg", "psycopg2", "telegram", "requests"} & sys.modules.keys()
        print("Startup and health succeeded without service configuration")
        """)
    result = subprocess.run(
        [sys.executable, "-B", "-c", code],
        cwd=Path(__file__).resolve().parents[2],
        env=environment,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Startup and health succeeded" in result.stdout


def test_missing_runtime_dependency_has_actionable_error():
    code = textwrap.dedent("""\
        import importlib.abc
        import sys

        class MissingFastAPI(importlib.abc.MetaPathFinder):
            def find_spec(self, fullname, path=None, target=None):
                if fullname == "fastapi":
                    raise ModuleNotFoundError("No module named 'fastapi'", name=fullname)

        sys.meta_path.insert(0, MissingFastAPI())
        import backend.app.main
        """)
    result = subprocess.run(
        [sys.executable, "-B", "-c", code],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode != 0
    assert "StockTracker V2 dependencies are missing" in result.stderr
    assert "python -m pip install -r backend/requirements.txt" in result.stderr
    assert "fastapi" in result.stderr
