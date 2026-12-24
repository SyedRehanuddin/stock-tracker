"""Loopback TLS server for Day 21; no credential arguments or access logs."""
import argparse
from pathlib import Path
import sys

# Windows Proactor TLS teardown emits callback errors on client resets.
# Select the standard selector transport explicitly; retain normal TLS/logging.
LOCAL_TLS_LOOP = 'asyncio:SelectorEventLoop' if sys.platform == 'win32' else 'asyncio'
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def build_app(target, origin, *, tracking_preview=False, clair_private=False, clair_private_ui=False,asa_private=False):
    from backend.app.main import create_app
    from backend.app.browser.config import BrowserSettings
    from backend.app.auth.config import AuthSettings
    from backend.app.database.config import DatabaseSettings
    from backend.app.database.safety import Target, assert_permissions
    from backend.app.database.session import build_engine
    from backend.app.database import migrations as m
    private = ROOT / '.local-operations/day21'
    settings = (m.load_target('test', 'application', env_file=ROOT / '.env').settings
                if target == 'test' else DatabaseSettings.from_environment(env_file=ROOT / '.env'))
    expected = 'stocktracker_v2_test' if target == 'test' else 'stocktracker_v2'
    if settings.url.database != expected or settings.url.username != 'stocktracker_app' or settings.url.host not in {'localhost', '127.0.0.1', '::1'}:
        raise ValueError('Dedicated local application target required.')
    engine = build_engine(settings)
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql('SET TRANSACTION READ ONLY')
            assert_permissions(connection, Target(settings, expected, 'stocktracker_app', target, 'application'))
            heads=m.migration_context(connection).get_current_heads()
            # 0023 adds isolated offline-plan tables only. Existing development
            # one-shot/history paths use unchanged 0022 tables; grants stay test-only.
            permitted={(m.REVISION,)}
            if heads not in permitted:
                raise ValueError(f'Current private server requires reviewed additive schema {m.REVISION}; preserve records before upgrade.')
            m.verify_schema(connection,revision=heads[0])
    finally:
        engine.dispose()
    app = create_app(database_settings=settings, tracking_preview=tracking_preview,
        clair_private=clair_private, clair_private_ui=clair_private_ui,asa_private=asa_private,
        auth_settings=AuthSettings.from_environment(env_file=ROOT / '.env'),
        browser_settings=BrowserSettings(origin, (private / 'csrf.key').read_bytes()))
    from backend.app.live_prices import live_prices_router
    app.include_router(live_prices_router())
    return app


def main():
    parser = argparse.ArgumentParser(description='StockTracker local TLS development server')
    parser.add_argument('--target', choices=('dev', 'test'), default='dev')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--origin', default='https://localhost:5173')
    parser.add_argument('--tracking-preview', action='store_true', help='Explicit local non-live saved-evidence preview; disabled by default')
    args = parser.parse_args()
    try:
        from urllib.parse import urlsplit
        parsed = urlsplit(args.origin)
        if (parsed.scheme != 'https' or parsed.hostname != 'localhost' or args.origin != 'https://' + parsed.netloc
            or parsed.username or parsed.password or not 1024 <= (parsed.port or 443) <= 65535
            or not 1024 <= args.port <= 65535):
            raise ValueError('Invalid loopback TLS configuration.')
        import uvicorn
        app = build_app(args.target, args.origin, tracking_preview=args.tracking_preview)
        private = ROOT / '.local-operations/day21'
        uvicorn.run(app, host='127.0.0.1', port=args.port, ssl_keyfile=str(private / 'server.key.pem'),
            ssl_certfile=str(private / 'server.cert.pem'), loop=LOCAL_TLS_LOOP, proxy_headers=False, access_log=False, log_level='critical')
    except Exception:
        print('BLOCKED: local TLS server configuration or database preflight failed; private details withheld.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
