"""No public delivery/enqueue endpoints; safe authenticated saved work reads."""
from fastapi.testclient import TestClient
import pytest


@pytest.mark.parametrize('header',[None,'Bearer bad','Basic fictional'])
def test_notification_history_requires_auth_and_no_store(header):
    from backend.app.main import create_app
    with TestClient(create_app()) as client:
        response=client.get('/api/notifications',headers={} if header is None else {'Authorization':header})
        assert response.status_code==401 and response.headers['cache-control']=='no-store'


def test_notification_api_is_read_only_with_minimal_safe_fields():
    from backend.app.main import create_app
    from backend.app.notifications.schemas import NotificationItem
    schema=create_app().openapi()
    assert set(schema['paths']['/api/notifications'])=={'get'}
    assert set(NotificationItem.model_fields)=={'id','event_id','product_id','channel','state','created_at','eligible_now'}
