"""Service-independent auth HTTP boundaries and redacted failures."""
import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize('path,method',[('/api/auth/me','get'),('/api/auth/logout','post')])
@pytest.mark.parametrize('authorization',[None,'Basic FICTIONAL','Bearer bad','Bearer '+'x'*500])
def test_missing_or_malformed_auth_is_401_without_database(path,method,authorization):
    from backend.app.main import create_app
    with TestClient(create_app()) as client:
        headers={} if authorization is None else {'Authorization':authorization}
        response=getattr(client,method)(path,headers=headers)
        assert response.status_code==401
        assert response.json()=={'detail':'Authentication required.'}
        assert response.headers['www-authenticate']=='Bearer'
        assert response.headers['cache-control']=='no-store'


def test_validation_never_echoes_submitted_password_or_extra_token():
    from backend.app.main import create_app
    with TestClient(create_app()) as client:
        marker='FICTIONAL-INPUT-SECRET'
        response=client.post('/api/auth/register',json={'email':'invalid','password':marker,'token':marker})
        assert response.status_code==422
        assert marker not in response.text and 'input' not in response.text
        assert response.headers['cache-control']=='no-store'


def test_a_common_new_password_is_refused_in_words():
    from backend.app.main import create_app
    from backend.app.auth.schemas import TOO_COMMON
    with TestClient(create_app()) as client:
        for path, body in (('/api/auth/register', {'email': 'fictional@example.com', 'password': 'Password@123'}),
                           ('/api/browser/auth/password/reset', {'code': 'x' * 43, 'new_password': 'Password@123'})):
            response = client.post(path, json=body)
            if path.startswith('/api/auth'):
                assert response.status_code == 422 and response.json() == {'detail': TOO_COMMON}
            assert 'Password@123' not in response.text


def test_database_configuration_failure_is_safe(monkeypatch):
    from backend.app.main import create_app
    from backend.app.auth import dependencies
    def fail(*args,**kwargs):raise ValueError('FICTIONAL-PRIVATE-URL')
    monkeypatch.setattr(dependencies,'load_database_settings',fail)
    with TestClient(create_app()) as client:
        response=client.post('/api/auth/login',json={'email':'fictional@example.com','password':'fictional-password'})
        assert response.status_code==503
        assert response.json()=={'detail':'Authentication service unavailable.'}
        assert 'FICTIONAL' not in response.text


def test_no_unrestricted_cors_or_auth_debug_routes():
    from backend.app.main import create_app
    with TestClient(create_app()) as client:
        schema=client.get('/openapi.json').json()
        assert set(schema['paths'])=={'/api/auth/delete-account','/api/tracker/bought','/api/tracker/bought/{purchase_id}','/api/tracker/products/{watch_id}/bought','/api/tracker/products/{watch_id}/shops','/api/tracker/products/{watch_id}/shops/find','/api/tracker/products/{watch_id}/shops/{asin}','/api/tracker/demo','/api/tracker/cutouts/next','/api/tracker/cutouts/{item_id}','/api/tracker/cutouts/{code}.webp','/api/tracker/shared/{code}','/api/tracker/products/{watch_id}/share','/api/tracker/alerts','/api/tracker/email','/api/browser/auth/email/confirm','/api/browser/auth/email/stop','/api/tracker/telegram/webhook','/api/browser/auth/password/forgot','/api/browser/auth/password/reset','/api/tracker/products','/api/tracker/products/{watch_id}','/api/tracker/products/{watch_id}/history','/api/tracker/products/{watch_id}/details','/api/tracker/updates','/api/tracker/products/{watch_id}/check','/api/tracker/telegram','/api/tracker/telegram/link','/api/tracker/telegram/confirm','/api/browser/auth/csrf','/api/browser/auth/register','/api/browser/auth/login','/api/browser/auth/logout','/health','/api/auth/register','/api/auth/login','/api/auth/me','/api/auth/logout','/api/auth/sessions', '/api/auth/sessions/{session_id}', '/api/auth/logout-all', '/api/auth/change-password'}
        response=client.options('/api/auth/login',headers={'Origin':'https://example.invalid','Access-Control-Request-Method':'POST'})
        assert 'access-control-allow-origin' not in response.headers


def test_runtime_startup_does_not_require_development_alembic_dependency():
    import subprocess,sys,textwrap
    from pathlib import Path
    code=textwrap.dedent("""
        import importlib.abc, sys
        class BlockAlembic(importlib.abc.MetaPathFinder):
            def find_spec(self,fullname,path=None,target=None):
                if fullname=='alembic' or fullname.startswith('alembic.'):
                    raise ModuleNotFoundError('Development-only dependency is unavailable')
        sys.meta_path.insert(0,BlockAlembic())
        from backend.app.main import app
        from fastapi.testclient import TestClient
        with TestClient(app) as client:
            assert client.get('/health').status_code==200
        assert 'alembic' not in sys.modules
    """)
    result=subprocess.run([sys.executable,'-B','-c',code],cwd=Path(__file__).resolve().parents[2],
        capture_output=True,text=True,timeout=20)
    assert result.returncode==0, 'Runtime startup incorrectly requires a development dependency.'
