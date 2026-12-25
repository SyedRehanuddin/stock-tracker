"""Registration, login, current-account identity and current-session logout."""
from uuid import UUID
from ipaddress import ip_address, IPv6Address
from fastapi import APIRouter, Depends, Request, Response, Query
from .dependencies import authenticated, get_runtime, require_token
from .schemas import (AccountResponse, LoginInput, LoginResponse, RegisterInput,
                      ReauthenticateInput, PasswordChangeInput, DeactivateInput, DeleteAccountInput, SessionPage)
from .account import AccountSecurityService
from .erase import erase
from .models import UNKNOWN_PEER
from .service import AuthService, Principal

router = APIRouter(prefix='/api/auth',tags=['authentication'])


def peer(request: Request) -> str:
    # Uvicorn must run with --no-proxy-headers. Never trust X-Forwarded-For here.
    host = request.client.host if request.client is not None else UNKNOWN_PEER
    try:
        address = ip_address(host.split('%', 1)[0])
        if isinstance(address, IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        return address.compressed
    except ValueError:
        return host[:255]


@router.post('/register',response_model=AccountResponse,status_code=201)
def register(data: RegisterInput, request: Request, runtime: AuthService = Depends(get_runtime)):
    return runtime.register(data,peer(request))


@router.post('/login',response_model=LoginResponse)
def login(data: LoginInput, request: Request, runtime: AuthService = Depends(get_runtime)):
    token,expires = runtime.login(data,peer(request))
    return LoginResponse(access_token=token,expires_at=expires)


@router.get('/me',response_model=AccountResponse)
def me(principal: Principal = Depends(authenticated)):
    return principal.account


@router.post('/logout',status_code=204)
def logout(principal: Principal = Depends(authenticated),runtime: AuthService = Depends(get_runtime)):
    runtime.logout(principal)
    return Response(status_code=204)


@router.get('/sessions', response_model=SessionPage)
def sessions(limit: int = Query(20, ge=1, le=100), cursor: UUID | None = None,
             token: str = Depends(require_token), runtime: AuthService = Depends(get_runtime)):
    return AccountSecurityService(runtime).sessions(token, limit, cursor)


@router.delete('/sessions/{session_id}', status_code=204)
def revoke_session(session_id: UUID, request: Request, token: str = Depends(require_token),
                   principal: Principal = Depends(authenticated), runtime: AuthService = Depends(get_runtime)):
    AccountSecurityService(runtime).revoke(token, session_id)
    response = Response(status_code=204)
    if request.state.browser_token is not None and principal.session_id == session_id:
        from ..browser.security import clear_cookies
        clear_cookies(response)
    return response


@router.post('/logout-all', status_code=204)
def logout_all(data: ReauthenticateInput, request: Request, token: str = Depends(require_token),
               runtime: AuthService = Depends(get_runtime)):
    AccountSecurityService(runtime).logout_all(token, data, peer(request))
    return Response(status_code=204)


@router.post('/change-password', status_code=204)
def change_password(data: PasswordChangeInput, request: Request, token: str = Depends(require_token),
                    runtime: AuthService = Depends(get_runtime)):
    AccountSecurityService(runtime).change_password(token, data, peer(request))
    return Response(status_code=204)


@router.post('/delete-account', status_code=204,
             description='Erases the person and everything that belongs to them. This cannot be undone.')
def delete_account(data: DeleteAccountInput, request: Request, token: str = Depends(require_token),
                   runtime: AuthService = Depends(get_runtime)):
    erase(runtime, token, data, peer(request))
    return Response(status_code=204)


@router.post('/deactivate', status_code=204,
             description='Self-deactivation disables access without erasing history. No public reactivation or recovery exists.')
def deactivate(data: DeactivateInput, request: Request, token: str = Depends(require_token),
               runtime: AuthService = Depends(get_runtime)):
    AccountSecurityService(runtime).deactivate(token, data, peer(request))
    return Response(status_code=204)
