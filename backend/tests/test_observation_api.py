"""Read-only observation routes are protected without startup/config I/O."""
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize('suffix',['latest-check','history'])
@pytest.mark.parametrize('header',[None,'Bearer bad','Basic fictional'])
def test_observation_routes_reject_missing_or_malformed_auth(suffix,header):
    from backend.app.main import create_app
    with TestClient(create_app()) as client:
        response=client.get('/api/watchlist/'+str(uuid4())+'/'+suffix,headers={} if header is None else {'Authorization':header})
        assert response.status_code==401 and response.headers['cache-control']=='no-store'


def test_no_public_stock_execution_endpoint():
    from backend.app.main import create_app
    with TestClient(create_app()) as client:
        paths=client.get('/openapi.json').json()['paths']
        for path in paths:
            if path.endswith(('/latest-check','/history')):assert set(paths[path])=={'get'}
        assert '/api/check' not in paths and '/api/stock-check' not in paths
