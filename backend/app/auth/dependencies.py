"""Lazy request-owned resources and explicit bearer authentication dependency."""
import re
from pathlib import Path
from fastapi import Depends, Request
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from ..database.config import DatabaseSettings
from ..database.safety import Target, assert_permissions

from ..database.session import build_engine
from .config import AuthSettings
from .service import AuthService, AuthFailure, unauthorized

ROOT = Path(__file__).resolve().parents[3]

bearer = HTTPBearer(auto_error=False)


def load_database_settings():
    return DatabaseSettings.from_environment(env_file=ROOT/'.env')


def get_runtime(request: Request):
    engine = None

    def open_engine():
        nonlocal engine
        shared = getattr(request.app.state, 'engine_source', None)
        if shared is not None:
            return shared()  # The hosted site keeps one checked pool; it is not closed per request.
        if engine is None:
            settings = request.app.state.database_settings or load_database_settings()
            if settings.url.host not in {'localhost','127.0.0.1','::1'} or settings.url.username!='stocktracker_app' or settings.url.database not in {'stocktracker_v2','stocktracker_v2_test'}:
                raise ValueError('Dedicated local application connection required.')
            candidate = build_engine(settings)
            try:
                target = Target(settings,settings.url.database,'stocktracker_app','local','application')
                with candidate.connect() as connection:
                    assert_permissions(connection,target)
            except Exception:
                candidate.dispose()
                raise
            engine = candidate
        return engine

    def config():
        return request.app.state.auth_settings or AuthSettings.from_environment(env_file=ROOT/'.env')

    try:
        yield AuthService(open_engine,config)
    except (AuthFailure, RequestValidationError):
        raise
    except Exception:
        # Exception conversion occurs before ASGI server logging. No raw request,
        # DBAPI statement, password/hash/token or connection URL escapes this boundary.
        raise AuthFailure(503,'Authentication service unavailable.') from None
    finally:
        if engine is not None:
            try:engine.dispose()
            except Exception:raise AuthFailure(503,'Authentication service unavailable.') from None


def require_token(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    cookie_token = getattr(request.state, 'browser_token', None)
    if cookie_token is not None:
        return cookie_token
    if credentials is None or credentials.scheme.lower()!='bearer' or not re.fullmatch(r'[A-Za-z0-9_-]{43}',credentials.credentials):
        raise unauthorized()
    return credentials.credentials


def authenticated(token: str = Depends(require_token), runtime: AuthService = Depends(get_runtime)):
    return runtime.authenticate(token)
