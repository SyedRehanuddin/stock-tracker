"""Watchlist routes remain private and catalog stays offline/service-independent."""
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize('method,path',[
    ('get','/api/watchlist'),('post','/api/watchlist'),
    ('get','/api/watchlist/'+str(uuid4())),('patch','/api/watchlist/'+str(uuid4())),
    ('delete','/api/watchlist/'+str(uuid4()))])
@pytest.mark.parametrize('header',[None,'Bearer bad','Basic fictional'])
def test_watchlist_rejects_anonymous_without_database(method,path,header):
    from backend.app.main import create_app
    with TestClient(create_app()) as client:
        response=getattr(client,method)(path,headers={} if header is None else {'Authorization':header})
        assert response.status_code==401
        assert response.headers['cache-control']=='no-store'
        assert response.json()=={'detail':'Authentication required.'}


def test_public_catalog_is_deterministic_and_never_calls_provider_or_database(monkeypatch):
    from backend.app.main import create_app
    from backend.app.providers.mock import MockStockProvider
    from backend.app.auth import dependencies
    def deny(*a,**kw):raise AssertionError('No database/stock checks for catalog')
    monkeypatch.setattr(MockStockProvider,'check',deny)
    monkeypatch.setattr(dependencies,'load_database_settings',deny)
    with TestClient(create_app()) as client:
        first=client.get('/api/mock-catalog')
        assert first.status_code==200 and first.json()==client.get('/api/mock-catalog').json()
        assert len(first.json())==3
        assert all(p['simulated'] and p['display_name'].startswith('[SIMULATED] ') for p in first.json())
        assert all(set(p)=={'namespace','product_id','display_name','context','simulated'} for p in first.json())
        assert client.get('/health').status_code==200
