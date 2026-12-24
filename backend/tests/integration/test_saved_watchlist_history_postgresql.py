"""Existing API contracts used together, on guarded synthetic PostgreSQL only."""
import secrets
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from backend.app.main import create_app
from backend.app.browser.config import BrowserSettings
from backend.app.browser.security import SESSION_COOKIE
from backend.app.database import models as db
from backend.app.watchlist.service import WatchlistService
from backend.app.watchlist.config import WatchlistSettings
from backend.app.real_checks.asa_routes import ASAEntry
from backend.tests.integration.test_clair_tracking_postgresql import native
from backend.tests.integration.test_clair_one_shot_postgresql import shot
from backend.tests.integration.test_amazon_onboarding_postgresql import amazon
from backend.tests.integration.test_watchlist_postgresql import watch
from backend.tests.integration.test_provider_quotas_postgresql import quota
from backend.tests.integration.test_clair_usd_postgresql import usd_wire
from backend.tests.integration.test_recurring_checks_postgresql import local_database_only

pytestmark=pytest.mark.db_integration


def private_client(w):
    origin='https://localhost:8445'
    app=create_app(database_settings=w.databases.app_target.settings,
        browser_settings=BrowserSettings(origin,secrets.token_bytes(64)),tracking_preview=True,clair_private=True)
    return TestClient(app,base_url=origin,client=('127.0.0.1',50000))


def test_mixed_general_and_pin_collection_keeps_native_receipt_private_and_usable(native,usd_wire):
    w=native;assert w.run_native_fixture(4299)[0].status=='PERSISTED'
    general=WatchlistService(w.auth,lambda:WatchlistSettings()).add_asa(w.watch.tokens[0],ASAEntry(input='B0GQTSHLLR',country='in'))
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE,w.watch.tokens[0])
        collection=client.get('/api/watchlist');assert collection.status_code==200
        assert {v['product']['context']['delivery_region'] for v in collection.json()['items']}=={'PIN:700001','GENERAL'}
        streams=client.get(f'/api/watchlist/{w.sub}/clair-private/streams').json()['items']
        assert len(streams)==1 and streams[0]['pin']=='700001'
        response=client.get(f'/api/watchlist/{w.sub}/clair-private/history?stream_id={w.stream}')
        assert response.status_code==200
        data=response.json();assert data['items'][0]['price']=={'amount':'4299','currency':'INR'}
        assert data['extrema']['lowest']==data['extrema']['highest']=={'amount':'4299','currency':'INR'}
        assert client.get(f'/api/watchlist/{general.subscription_id}/clair-private/streams').json()['items']==[]
        client.cookies.set(SESSION_COOKIE,w.watch.tokens[1])
        assert client.get(f'/api/watchlist/{w.sub}/clair-private/history?stream_id={w.stream}').status_code==404
    with w.databases.application.connect() as c:
        assert c.scalar(select(func.count()).select_from(db.NotificationOutbox))==0
        assert c.scalar(select(db.UserSubscription.status).where(db.UserSubscription.id==w.sub))=='PAUSED'


def test_latest_unknown_stays_a_gap_while_prior_tracked_price_is_retained(native,usd_wire):
    w=native;w.run_native_fixture(4299);w.run_native_fixture(state='UNKNOWN')
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE,w.watch.tokens[0])
        data=client.get(f'/api/watchlist/{w.sub}/clair-private/history?stream_id={w.stream}').json()
        assert [v['availability'] for v in data['items']]==['AVAILABLE','UNKNOWN']
        assert data['items'][-1]['price'] is None and data['items'][-1]['gap_reason']=='UNKNOWN'
        assert data['extrema']['price_count']==1 and data['extrema']['observation_count']==2
        assert data['extrema']['lowest']==data['extrema']['highest']=={'amount':'4299','currency':'INR'}


def test_shared_product_does_not_transfer_another_owners_native_history(native,usd_wire):
    w=native;w.run_native_fixture(4299)
    other=w.watch.call('post','/api/watchlist/amazon',who=1,json={'input':'B0GQTSHLLR','country':'in','pin':'700001'})
    assert other.status_code==201
    with private_client(w) as client:
        client.cookies.set(SESSION_COOKIE,w.watch.tokens[1])
        response=client.get(f"/api/watchlist/{other.json()['subscription_id']}/clair-private/history?stream_id={w.stream}")
        assert response.status_code==200 and response.json()['items']==[]
        assert response.json()['extrema']=={'lowest':None,'highest':None,'price_count':0,'observation_count':0}
