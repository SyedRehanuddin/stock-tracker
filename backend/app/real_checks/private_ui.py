"""Explicitly embedded static React entry, never mounted by the public app/Vite."""
import re
from pathlib import Path
from fastapi import Request
from fastapi.responses import HTMLResponse, FileResponse
from ..auth.service import AuthFailure
from ..tracking_reads.policy import local_preview_allowed

DIST = Path(__file__).resolve().parents[3] / '.local-operations' / 'clair-ui' / 'dist'


def install_private_ui(app):
    def guard(request):
        if not app.state.clair_private or not local_preview_allowed(request, navigation=True):
            raise AuthFailure(404, 'Not found.')
        from ..browser.middleware import configuration
        # Top-level navigation legitimately uses Sec-Fetch-Site:none. This HTML
        # exception never applies to API/cookie/mutation guards or foreign hosts.
        if configuration(request).origin != 'https://' + request.headers.get('host', ''):
            raise AuthFailure(404, 'Not found.')

    @app.get('/clair-private/', include_in_schema=False)
    def screen(request: Request):
        guard(request)
        path = DIST / 'clair-private.html'
        if not path.is_file() or path.is_symlink():
            raise AuthFailure(503, 'Build the private frontend entry before opening it.')
        html = path.read_text(encoding='utf-8').replace('"/assets/', '"/clair-private/assets/')
        return HTMLResponse(html, headers={
            'Cache-Control': 'no-store', 'Referrer-Policy': 'same-origin', 'X-Content-Type-Options': 'nosniff',
            'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'none'; font-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"})

    @app.get('/clair-private/assets/{name}', include_in_schema=False)
    def asset(name: str, request: Request):
        guard(request)
        if not re.fullmatch(r'[A-Za-z0-9_-]+\.(?:js|css|woff2)', name):
            raise AuthFailure(404, 'Not found.')
        path = DIST / 'assets' / name
        if not path.is_file() or path.is_symlink() or path.resolve().parent != (DIST / 'assets').resolve():
            raise AuthFailure(404, 'Not found.')
        return FileResponse(path, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})
