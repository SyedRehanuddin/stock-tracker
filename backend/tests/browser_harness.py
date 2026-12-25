"""Narrow fixture controls for serial local HTTPS browser tests. Not an API."""
import argparse
from datetime import timedelta
import json
import re
import sys
import time
from pathlib import Path
from uuid import UUID
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sqlalchemy import delete, func, select, update
from backend.app.database import migrations as m
from backend.app.database.session import build_engine
from backend.app.database.models import User
from backend.app.auth.models import AuthSession, AuthRateLimit, PasswordCredential
from backend.app.auth.service import login_keys, rate_key
from backend.app.tracker.models import TrackerUsage

ACTIONS = ('login', 'register', 'reauth')


def validate_claim(prefix, claim):
    if (not re.fullmatch(r'fictional-browser-ui-[0-9a-f]{32}-', prefix)
        or claim.get('prefix') != prefix
        or not isinstance(claim.get('created'), (float, int))
        or not 0 <= time.time() - claim['created'] < 900):
        raise ValueError('A current successful browser-run preflight is required.')


def owned_cleanup_keys(prefix, emails, rows, claim, owner_ids=()):
    """Prove paired account/peer reservations; never delete an unproven bucket."""
    validate_claim(prefix, claim)
    if any(not email.startswith(prefix) or not email.endswith('@example.com') for email in emails):
        raise ValueError('Foreign fixture account.')
    account_keys = {rate_key(action, 'account', email) for action in ACTIONS for email in emails}
    # Day 17 high-impact actions reserve the immutable owner UUID, not email.
    # Caller derives these IDs only from the exact guarded run's users below.
    owners = {str(UUID(str(owner))) for owner in owner_ids}
    account_keys |= {rate_key('reauth', 'account', owner) for owner in owners}
    peers = {rate_key(action, 'peer', '127.0.0.1') for action in ACTIONS}
    if set(rows) - account_keys - peers:
        raise ValueError('Foreign fixture counter.')
    for action in ACTIONS:
        peer = rate_key(action, 'peer', '127.0.0.1')
        owned = sum(rows.get(rate_key(action, 'account', email), 0) for email in emails)
        if action == 'reauth':
            owned += sum(rows.get(rate_key(action, 'account', owner), 0) for owner in owners)
        if rows.get(peer, 0) != owned:
            raise ValueError('Shared peer counter ownership is not proven.')
    # Delete only observed, locked rows; never newly inserted shared keys.
    return set(rows)


def require_empty(connection):
    from backend.app.database.base import Base
    if any(connection.scalar(select(func.count()).select_from(Base.metadata.tables['stocktracker.' + name]))
           for name in m.TABLES):
        raise ValueError('Test database must be empty.')


def run(action, prefix):
    if not re.fullmatch(r'fictional-browser-ui-[0-9a-f]{32}-', prefix):
        raise ValueError('Invalid fixture namespace.')
    claim_path = m.ROOT / '.local-operations/day21/browser-runs' / (prefix + '.json')
    claim = None if action == 'preflight' else json.loads(claim_path.read_text(encoding='utf-8'))
    if claim is not None:
        validate_claim(prefix, claim)
    target = m.load_target('test', 'application', env_file=m.ROOT / '.env')
    engine = build_engine(target.settings)
    peer_keys = [rate_key(action, 'peer', '127.0.0.1') for action in ACTIONS]
    try:
        with engine.begin() as connection:
            m.assert_permissions(connection, target)
            if action == 'preflight':
                m.verify_schema(connection)
                require_empty(connection)
                claim_path.parent.mkdir(parents=True, exist_ok=True)
                with claim_path.open('x', encoding='utf-8') as stream:
                    json.dump({'prefix': prefix, 'created': time.time()}, stream)
            elif action == 'finish':
                require_empty(connection)
                claim_path.unlink()
            else:
                emails = list(connection.scalars(select(User.email).where(User.email.startswith(prefix))))
                owner_ids = list(connection.scalars(select(User.id).where(User.email.in_(emails))))
                ids = select(User.id).where(User.email.in_(emails))
                if action in {'cleanup', 'rate-limit'}:
                    keys = peer_keys + [rate_key(action, 'account', email) for action in ACTIONS for email in emails]
                    keys += [rate_key('reauth', 'account', str(owner)) for owner in owner_ids]
                    rows = dict(connection.execute(select(AuthRateLimit.key_digest, AuthRateLimit.attempts)
                        .where(AuthRateLimit.key_digest.in_(keys)).order_by(AuthRateLimit.key_digest).with_for_update()).all())
                    proven = owned_cleanup_keys(prefix, emails, rows, claim, owner_ids)
                if action == 'cleanup':
                    connection.execute(delete(AuthSession).where(AuthSession.user_id.in_(ids)))
                    connection.execute(delete(PasswordCredential).where(PasswordCredential.user_id.in_(ids)))
                    connection.execute(delete(User).where(User.email.in_(emails)))
                    connection.execute(delete(AuthRateLimit).where(AuthRateLimit.key_digest.in_([*proven, *(login_keys(email, '127.0.0.1')[1] for email in emails)])))
                    connection.execute(delete(TrackerUsage).where(TrackerUsage.name.like('accounts:%')))
                elif action == 'expire':
                    now = connection.scalar(select(func.clock_timestamp()))
                    connection.execute(update(AuthSession).where(AuthSession.user_id.in_(ids)).values(
                        created_at=now-timedelta(seconds=180), expires_at=now-timedelta(seconds=1)))
                elif action == 'revoke':
                    connection.execute(update(AuthSession).where(AuthSession.user_id.in_(ids)).values(revoked_at=func.clock_timestamp()))
                elif action == 'rate-limit':
                    peer = rate_key('login', 'peer', '127.0.0.1')
                    if not emails or peer not in rows:
                        raise ValueError('Owned login attempts required.')
                    delta = 0
                    for email in emails:
                        key = rate_key('login', 'account', email)
                        if key not in rows or rows[key] > 5:
                            raise ValueError('Owned login counter required.')
                        delta += 5 - rows[key]
                        connection.execute(update(AuthRateLimit).where(AuthRateLimit.key_digest == key).values(attempts=5))
                        connection.execute(update(AuthRateLimit).where(AuthRateLimit.key_digest == login_keys(email, '127.0.0.1')[1]).values(attempts=5))
                    connection.execute(update(AuthRateLimit).where(AuthRateLimit.key_digest == peer).values(attempts=rows[peer]+delta))
                else:
                    raise ValueError('Unknown fixture action.')
        return {'ok': True}
    finally:
        engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('preflight', 'cleanup', 'finish', 'expire', 'revoke', 'rate-limit'))
    parser.add_argument('prefix')
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.action, args.prefix)))
    except Exception:
        print('{"ok": false, "error": "Guarded browser fixture failed; private details withheld."}')
        raise SystemExit(1) from None
