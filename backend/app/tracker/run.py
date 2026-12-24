"""One scheduled run for every user:  python -m backend.app.tracker.run

Prints no keys, names, email addresses or chat numbers.
"""
import json
import sys

from ..auth.dependencies import load_database_settings
from ..database.session import build_engine
from .checker import Checker
from .providers import http_client, load_keys


def main():
    keys = load_keys()
    missing = [name for name in ('BRIGHTDATA_API_KEY', 'TELEGRAM_BOT_TOKEN') if name not in keys]
    if missing:
        print(f'Missing: {", ".join(missing)}.', file=sys.stderr)
        return 1
    engine = build_engine(load_database_settings())
    try:
        with http_client() as client:
            result = Checker(engine, client, keys, out=print).run()
    except Exception as error:
        print(f'The run stopped early ({type(error).__name__}).', file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    if result is None:
        print('Another run is still busy.')
        return 0
    print(json.dumps(result))
    return 1 if result['due'] and not result['checked'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
