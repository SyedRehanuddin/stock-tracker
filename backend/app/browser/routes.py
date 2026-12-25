"""Cookie transport only: no opaque session value is serialized as JSON."""
from datetime import datetime, timezone
import secrets
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from ..auth.dependencies import get_runtime, authenticated
from ..auth.schemas import AccountResponse, LoginInput, RegisterInput
from ..auth.routes import peer
from ..auth.security import token_digest
from ..tracker import limits
from .security import SESSION_COOKIE, PREAUTH_COOKIE, sign_csrf, set_cookie, clear_cookies, TTL

router = APIRouter(prefix='/api/browser/auth', tags=['browser authentication'])


class CSRFResponse(BaseModel):
    csrf_token: str


@router.get('/csrf', response_model=CSRFResponse)
def csrf(request: Request, response: Response, runtime=Depends(get_runtime)):
    token = request.state.browser_token
    if token is not None:
        runtime.authenticate(token)
        purpose, binding = 'session', token_digest(token)
    else:
        purpose, binding = 'preauth', secrets.token_urlsafe(32)
        set_cookie(response, PREAUTH_COOKIE, binding, TTL)
    return CSRFResponse(csrf_token=sign_csrf(request.state.browser_settings.csrf_key, purpose, binding))


@router.post('/register', response_model=AccountResponse, status_code=201)
def register(data: RegisterInput, request: Request, runtime=Depends(get_runtime)):
    if request.state.browser_token is not None:
        runtime.authenticate(request.state.browser_token)
    return runtime.register(data, peer(request), daily_limit=limits.ACCOUNTS_PER_VISITOR)


@router.post('/login', response_model=AccountResponse)
def login(data: LoginInput, request: Request, response: Response, runtime=Depends(get_runtime)):
    current = request.state.browser_token
    if current is not None:
        runtime.authenticate(current)
    token, expires, account = runtime.login_browser(data, peer(request), replace_token=current)
    # Floor remaining lifetime so the browser cannot retain it beyond DB expiry.
    remaining = max(0, int((expires - datetime.now(timezone.utc)).total_seconds()))
    set_cookie(response, SESSION_COOKIE, token, remaining)
    set_cookie(response, PREAUTH_COOKIE, '', 0)
    return account


@router.post('/logout', status_code=204)
def logout(principal=Depends(authenticated), runtime=Depends(get_runtime)):
    runtime.logout(principal)
    response = Response(status_code=204)
    clear_cookies(response)
    return response
