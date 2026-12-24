"""Copy the accounts and tracked products from this PC to the empty online database, once.

  python tools/copy_to_hosted.py          only counts
  python tools/copy_to_hosted.py --copy   copies everything, or nothing if anything goes wrong

Reads DATABASE_URL from .env here and the online address from HOSTED_DATABASE_URL.
Sign-ins are not copied, so everyone signs in again. The usage counts are, because the
free allowances are shared.
"""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import func, insert, select
from backend.app.auth import models as _auth  # noqa: F401  Registers the tables.
from backend.app.database import models as _models  # noqa: F401
from backend.app.database.base import Base
from backend.app.database.config import DatabaseSettings
from backend.app.database.safety import hosted_database
from backend.app.database.session import build_engine
from backend.app.tracker import models as _tracker  # noqa: F401

TABLES = ('users', 'password_credentials', 'user_settings', 'tracker_items', 'tracker_prices',
          'tracker_watches', 'tracker_telegram', 'tracker_usage')


def main(copy, here_env):
    here = DatabaseSettings.from_environment(environ={}, env_file=here_env)
    if here.url.host not in {'localhost', '127.0.0.1', '::1'} or here.url.database != 'stocktracker_v2':
        raise SystemExit('The first database must be the one on this PC.')
    there = hosted_database(DatabaseSettings.from_url(os.environ.get('HOSTED_DATABASE_URL')), 'stocktracker_app')
    tables = [Base.metadata.tables['stocktracker.' + name] for name in TABLES]
    source, target = build_engine(here), build_engine(there)
    try:
        with source.connect() as old, target.begin() as new:
            old.exec_driver_sql('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            for table in tables:
                if new.scalar(select(func.count()).select_from(table)):
                    raise SystemExit(f'The online table {table.name} is not empty. Nothing was changed.')
                rows = [dict(row) for row in old.execute(select(table)).mappings()]
                if copy and rows:
                    new.execute(insert(table), rows)
                    if new.scalar(select(func.count()).select_from(table)) != len(rows):
                        raise SystemExit(f'{table.name} did not match. Nothing was changed.')
                print(f'{table.name}: {len(rows)}' + (' copied' if copy else ''))
    finally:
        source.dispose()
        target.dispose()


if __name__ == '__main__':
    main('--copy' in sys.argv, Path(os.environ.get('LOCAL_ENV_FILE', ROOT / '.env')))
