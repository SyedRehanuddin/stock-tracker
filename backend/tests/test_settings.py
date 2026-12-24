"""Strict public settings contracts; no external services or private configuration."""
import pytest


@pytest.mark.parametrize('key',['paused','notifications_enabled','email_enabled','telegram_enabled'])
@pytest.mark.parametrize('value',[None,0,1,'true','false',1.0,[],{}])
def test_settings_boolean_fields_are_strict_and_non_nullable(key,value):
    from pydantic import ValidationError
    from backend.app.settings.schemas import SettingsPatch
    with pytest.raises(ValidationError):SettingsPatch.model_validate({key:value})


@pytest.mark.parametrize('value',[None,True,False,0,-1,1,59,2147483648,1.5,'900'])
def test_both_public_intervals_reject_invalid_values(value):
    from pydantic import ValidationError
    from backend.app.settings.schemas import SettingsPatch,TrackingPatch
    for model,key in ((SettingsPatch,'default_check_interval_seconds'),(TrackingPatch,'interval_seconds')):
        with pytest.raises(ValidationError):model.model_validate({key:value})


def test_partial_fields_boundaries_and_exact_effective_defaults():
    from backend.app.settings.schemas import SettingsPatch,TrackingPatch,SettingsResponse
    from backend.app.database.models import UserSettings
    for value in (60,900,2147483647):
        assert TrackingPatch(interval_seconds=value).model_fields_set=={'interval_seconds'}
        assert SettingsPatch(default_check_interval_seconds=value).default_check_interval_seconds==value
    defaults=SettingsResponse()
    expected={'paused':False,'notifications_enabled':True,'email_enabled':True,'telegram_enabled':False,
        'notification_mode':'CHANGE_ONLY','default_check_interval_seconds':900}
    assert defaults.model_dump(exclude={'capabilities'})==expected
    for key,value in expected.items():
        stored=str(UserSettings.__table__.c[key].server_default.arg)
        assert stored==str(value).lower() if type(value) is bool else stored==str(value)
    assert defaults.capabilities.every_check_supported is False
    assert defaults.capabilities.writable_notification_modes==['CHANGE_ONLY']
    assert defaults.capabilities.external_delivery_enabled is False


@pytest.mark.parametrize('data',[{}, {'user_id':'fictional'}, {'role':'ADMIN'}, {'status':'DISABLED'},
    {'email_verified_at':'2030-01-01'}, {'telegram_binding_id':'fictional'}, {'email_authorization_id':'fictional'},
    {'scheduler_turn':0}, {'notification_mode':'EVERY_CHECK'}, {'paused':True,'email_enabled':None}])
def test_settings_reject_empty_unknown_private_or_unsupported_changes(data):
    from pydantic import ValidationError
    from backend.app.settings.schemas import SettingsPatch
    with pytest.raises(ValidationError):SettingsPatch.model_validate(data)


@pytest.mark.parametrize('data',[{}, {'paused':None}, {'paused':1}, {'paused':'true'}, {'next_check_at':'2030-01-01'},
                               {'user_id':'fictional'}, {'status':'ACTIVE'}, {'interval_seconds':900,'product_id':'SIM-ORBIT-MOUSE'}])
def test_tracking_rejects_private_fields_null_and_coercions(data):
    from pydantic import ValidationError
    from backend.app.settings.schemas import TrackingPatch
    with pytest.raises(ValidationError):TrackingPatch.model_validate(data)


def test_settings_routes_require_authentication_and_remain_no_store():
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    with TestClient(create_app()) as client:
        for method,path in [('get','/api/settings'),('patch','/api/settings'),
                            ('get','/api/watchlist/00000000-0000-4000-8000-000000000015/tracking'),
                            ('patch','/api/watchlist/00000000-0000-4000-8000-000000000015/tracking')]:
            response=getattr(client,method)(path)
            assert response.status_code==401 and response.headers['cache-control']=='no-store'
