"""Explicit loopback HTTPS read-only native UI; starts no provider or worker."""
import argparse
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.day21_server import build_app, ROOT, LOCAL_TLS_LOOP


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', choices=('test', 'dev'), default='dev')
    parser.add_argument('--port', type=int, default=8443)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535: raise ValueError('Bounded local port required')
    try:
        import uvicorn
        origin = f'https://localhost:{args.port}'
        app = build_app(args.target, origin, tracking_preview=True, clair_private=True, clair_private_ui=True)
        private = ROOT / '.local-operations/day21'
        uvicorn.run(app, host='127.0.0.1', port=args.port, loop=LOCAL_TLS_LOOP,
            ssl_keyfile=str(private/'server.key.pem'), ssl_certfile=str(private/'server.cert.pem'),
            proxy_headers=False, access_log=False, log_level='warning')
    except Exception:
        print('Private HTTPS preflight failed; details withheld.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__': raise SystemExit(main())
