"""Fail closed before parsing payloads, reserving attempts or opening storage."""
from urllib.parse import urlsplit
from pathlib import Path
from fastapi.responses import JSONResponse
from ..auth.service import AuthFailure, unauthorized
from ..auth.security import token_digest
from .config import BrowserSettings
from .security import (SESSION_COOKIE, PREAUTH_COOKIE, TOKEN_PATTERN, valid_csrf, clear_cookies)

ROOT = Path(__file__).resolve().parents[3]
UNSAFE = {'POST', 'PUT', 'PATCH', 'DELETE'}


def rejected():
    return AuthFailure(403, 'Browser request rejected.')


def configuration(request):
    if request.app.state.browser_settings is not None:
        return request.app.state.browser_settings
    try:
        return BrowserSettings.from_environment(env_file=ROOT / '.local-operations/day21/browser.env')
    except Exception:
        raise AuthFailure(503, 'Browser service unavailable.') from None


def source_allowed(request, settings, *, required):
    if request.scope.get('scheme') != 'https' or request.headers.get('host') != urlsplit(settings.origin).netloc:
        raise rejected()
    if request.headers.get('sec-fetch-site') not in (None, 'same-origin'):
        raise rejected()
    origin, referer = request.headers.get('origin'), request.headers.get('referer')
    if origin is not None and origin != settings.origin:
        raise rejected()
    if referer is not None:
        try:
            parsed = urlsplit(referer)
            if (parsed.username or parsed.password or parsed.fragment
                or parsed.scheme + '://' + parsed.netloc != settings.origin):
                raise rejected()
        except ValueError:
            raise rejected() from None
    if required and origin is None and referer is None:
        raise rejected()


def guard(request):
    request.state.browser_token = None
    if not request.url.path.startswith('/api/'):
        return
    # Starlette's mapping joins duplicate values; inspect raw ASGI pairs first.
    singles = {b'authorization', b'cookie', b'origin', b'referer', b'host', b'sec-fetch-site',
               b'x-csrf-token', b'x-stocktracker-csrf', b'content-type', b'sec-fetch-mode', b'sec-fetch-dest'}
    names = [key.lower() for key, _ in request.scope['headers']]
    if any(names.count(name) > 1 for name in singles):
        raise rejected()
    cookies = {}
    for piece in request.headers.get('cookie', '').split(';'):
        if not piece.strip():
            continue
        name, separator, value = piece.strip().partition('=')
        if not separator or name in cookies:
            raise rejected()
        cookies[name] = value
    session = cookies.get(SESSION_COOKIE)
    preauth = cookies.get(PREAUTH_COOKIE)
    if session is not None and 'authorization' in request.headers:
        raise rejected()
    is_browser = request.url.path.startswith('/api/browser/')
    if request.url.path in {'/api/auth/login', '/api/auth/register'}:
        if (session is not None or preauth is not None
            or any(name in request.headers for name in ('origin', 'referer', 'sec-fetch-site', 'sec-fetch-mode', 'sec-fetch-dest'))):
            raise rejected()
    if not is_browser and session is None:
        return
    # Reject bare bootstrap before touching private configuration.
    bootstrap = request.url.path == '/api/browser/auth/csrf' and request.method == 'GET'
    if bootstrap:
        if (request.headers.get('x-stocktracker-csrf') != 'bootstrap'
            or request.headers.get('sec-fetch-mode') not in (None, 'cors', 'same-origin')
            or request.headers.get('sec-fetch-dest') not in (None, 'empty')):
            raise rejected()
    if is_browser and 'authorization' in request.headers:
        raise rejected()
    settings = configuration(request)
    source_allowed(request, settings, required=bootstrap or request.method in UNSAFE)
    request.state.browser_settings = settings
    if session is not None:
        if not TOKEN_PATTERN.fullmatch(session):
            raise unauthorized()
        request.state.browser_token = session
    if request.method in UNSAFE:
        # Every browser mutation explicitly declares JSON, including bodyless
        # logout/delete. This also covers chunked bodies without Content-Length.
        content_type = request.headers.get('content-type', '')
        if content_type.split(';', 1)[0].strip().lower() != 'application/json':
            raise rejected()
        binding = token_digest(session) if session is not None else preauth
        if binding is None or (session is None and not TOKEN_PATTERN.fullmatch(binding)):
            raise rejected()
        if not valid_csrf(settings.csrf_key, request.headers.get('x-csrf-token'),
                          'session' if session is not None else 'preauth', binding):
            raise rejected()


async def browser_security(request, call_next):
    try:
        guard(request)
        response = await call_next(request)
    except AuthFailure as error:
        response = JSONResponse(status_code=error.status, content={'detail': error.detail}, headers=error.headers)
    # A cut-out is the one public thing here, and its address changes with its content.
    kept = request.url.path.startswith('/api/tracker/cutouts/') and request.method == 'GET' and response.status_code == 200
    if request.url.path.startswith('/api/') and not kept:
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Pragma'] = 'no-cache'
    invalidation = request.url.path in {'/api/auth/logout', '/api/auth/logout-all',
        '/api/auth/change-password', '/api/auth/delete-account'} and 200 <= response.status_code < 300
    if SESSION_COOKIE in request.cookies and (response.status_code == 401 or invalidation):
        clear_cookies(response)
    return response
