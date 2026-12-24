"""Explicit private ASA HTTPS APIs only. Starts no provider/worker/approval."""
import argparse
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.day21_server import build_app, ROOT, LOCAL_TLS_LOOP


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target',choices=('test','dev'),default='dev')
    parser.add_argument('--port',type=int,default=8444)
    args=parser.parse_args()
    try:
        if not 1024<=args.port<=65535:raise ValueError()
        import uvicorn
        app=build_app(args.target,f'https://localhost:{args.port}',tracking_preview=True,asa_private=True)
        private=ROOT/'.local-operations/day21'
        uvicorn.run(app,host='127.0.0.1',port=args.port,loop=LOCAL_TLS_LOOP,proxy_headers=False,
            ssl_keyfile=str(private/'server.key.pem'),ssl_certfile=str(private/'server.cert.pem'),
            access_log=False,log_level='warning')
        return 0
    except Exception:
        print('Private ASA HTTPS configuration failed; details withheld.',file=sys.stderr)
        return 1


if __name__=='__main__':raise SystemExit(main())
