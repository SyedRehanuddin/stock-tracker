"""Authenticated effective settings; strict owner-only partial mutations."""
from fastapi import APIRouter,Depends
from ..auth.dependencies import get_runtime,require_token
from .schemas import SettingsPatch,SettingsResponse
from .service import SettingsService

router=APIRouter(prefix='/api/settings',tags=['personal settings'])


@router.get('',response_model=SettingsResponse)
def read_settings(token: str=Depends(require_token),runtime=Depends(get_runtime)):
    return SettingsService(runtime).read(token)


@router.patch('',response_model=SettingsResponse)
def patch_settings(data: SettingsPatch,token: str=Depends(require_token),runtime=Depends(get_runtime)):
    return SettingsService(runtime).patch(token,data)
