"""Guarded Day 22 browser fixture graph. Test DB only; never an application API."""
import json
import re
import sys
from pathlib import Path
from uuid import UUID
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from backend.tests import browser_harness as browser
from backend.app.database import migrations as m
from backend.app.database.models import Product, User, UserSubscription, UserSettings, StockCheckAttempt, StockEvent, NotificationOutbox
from backend.app.database.session import build_engine
from backend.app.auth.models import AuthRateLimit
from backend.app.auth.service import rate_key
from backend.app.watchlist.catalog import catalog
from backend.app.observations.execution import MockCheckExecutor
from backend.app.providers.models import ProductIdentity


def validate_graph(prefix, claim, graph, owners, product_owners):
    browser.validate_claim(prefix, claim)
    if set(graph) != {'owners', 'products'} or set(graph['owners']) != set(owners):
        raise ValueError('Fixture ownership changed.')
    products = set(graph['products'])
    if len(products) > 3 or any(not set(users) <= set(owners) for users in product_owners.values()):
        raise ValueError('Foreign product subscriber.')
    if set(product_owners) != products:
        raise ValueError('Fixture product graph changed.')


def run(action, prefix):
    if not re.fullmatch(r'fictional-browser-ui-[0-9a-f]{32}-', prefix):
        raise ValueError('Invalid fixture namespace.')
    if action in {'preflight', 'finish', 'expire', 'revoke'}:
        return browser.run(action, prefix)
    claim_path = m.ROOT / '.local-operations/day21/browser-runs' / (prefix + '.json')
    claim = json.loads(claim_path.read_text(encoding='utf-8'))
    browser.validate_claim(prefix, claim)
    graph_path = m.ROOT / '.local-operations/day22/browser-runs' / (prefix + '.json')
    if action == 'cleanup' and not graph_path.exists():
        return browser.run('cleanup', prefix)
    target = m.load_target('test', 'application', env_file=m.ROOT / '.env')
    engine = build_engine(target.settings)
    try:
        with Session(engine) as session, session.begin():
            m.assert_permissions(session.connection(), target)
            m.verify_schema(session.connection())
            users = list(session.scalars(select(User).where(User.email.startswith(prefix)).order_by(User.created_at, User.id)))
            owners = [str(user.id) for user in users]
            if not users or len(users) > 2:
                raise ValueError('One or two owned fixture accounts required.')
            if action in {'seed', 'seed-unchecked'}:
                if graph_path.exists() or session.scalar(select(Product.id).limit(1)) is not None:
                    raise ValueError('Refuse to overwrite an existing fixture graph.')
                products = []
                for item in catalog():
                    if action == 'seed-unchecked' and item.product_id != 'SIM-COMET-BEACON':
                        continue
                    if len(users) == 1 and action == 'seed' and item.product_id == 'SIM-COMET-BEACON':
                        continue
                    product = Product(namespace='mock', external_id=item.product_id, display_name=item.display_name, simulated=True)
                    session.add(product); session.flush()
                    who = 1 if len(users) == 2 and item.product_id == 'SIM-COMET-BEACON' else 0
                    session.add(UserSubscription(user_id=users[who].id, product_id=product.id, label='Private beacon' if who else 'Personal desk setup'))
                    session.flush(); products.append(str(product.id))
                    steps = 3 if item.product_id == 'SIM-ORBIT-MOUSE' else 2 if item.product_id == 'SIM-NEBULA-KEYBOARD' else 0
                    for _ in range(steps):
                        MockCheckExecutor(target).check_in_session(session, ProductIdentity('mock', item.product_id))
                # Save the bounded ownership claim before commit; never print identities or credentials.
                graph_path.parent.mkdir(parents=True, exist_ok=True)
                with graph_path.open('x', encoding='utf-8') as stream:
                    json.dump({'owners': owners, 'products': products}, stream)
            elif action == 'cleanup':
                graph = json.loads(graph_path.read_text(encoding='utf-8'))
                product_ids = [UUID(value) for value in graph['products']]
                actual_products = list(session.scalars(select(Product).where(Product.id.in_(product_ids))))
                supported = {item.product_id for item in catalog()}
                if {row.id for row in actual_products} != set(product_ids) or any(row.namespace != 'mock' or not row.simulated or row.external_id not in supported for row in actual_products):
                    raise ValueError('Fixture product identity changed.')
                product_owners = {str(value): [] for value in product_ids}
                for product, owner in session.execute(select(UserSubscription.product_id, UserSubscription.user_id).where(UserSubscription.product_id.in_(product_ids))):
                    product_owners[str(product)].append(str(owner))
                validate_graph(prefix, claim, graph, owners, product_owners)
                if session.scalar(select(UserSubscription.id).where(UserSubscription.user_id.in_([user.id for user in users]), UserSubscription.product_id.not_in(product_ids)).limit(1)) is not None:
                    raise ValueError('Unexpected subscription outside the fixture claim.')
                emails = [user.email for user in users]
                keys = [rate_key(a, 'peer', '127.0.0.1') for a in browser.ACTIONS] + [rate_key(a, 'account', email) for a in browser.ACTIONS for email in emails]
                rows = dict(session.execute(select(AuthRateLimit.key_digest, AuthRateLimit.attempts).where(AuthRateLimit.key_digest.in_(keys)).order_by(AuthRateLimit.key_digest).with_for_update()).all())
                browser.owned_cleanup_keys(prefix, emails, rows, claim)
                foreign = session.scalar(select(NotificationOutbox.id).where(NotificationOutbox.product_id.in_(product_ids), NotificationOutbox.recipient_id.not_in([user.id for user in users])).limit(1))
                if foreign is not None:
                    raise ValueError('Foreign recipient in fixture graph.')
                session.execute(delete(NotificationOutbox).where(NotificationOutbox.product_id.in_(product_ids)))
                session.execute(delete(StockEvent).where(StockEvent.product_id.in_(product_ids)))
                session.execute(delete(StockCheckAttempt).where(StockCheckAttempt.product_id.in_(product_ids)))
                session.execute(delete(UserSubscription).where(UserSubscription.product_id.in_(product_ids)))
                session.execute(delete(UserSettings).where(UserSettings.user_id.in_([user.id for user in users])))
                session.execute(delete(Product).where(Product.id.in_(product_ids)))
            else:
                raise ValueError('Unsupported dashboard fixture action.')
        if action == 'cleanup':
            result = browser.run('cleanup', prefix)
            graph_path.unlink()
            return result
        return {'ok': True}
    finally:
        engine.dispose()


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3:
            raise ValueError('Expected action and run prefix.')
        print(json.dumps(run(*sys.argv[1:])))
    except Exception:
        print('{"ok": false, "error": "Guarded dashboard fixture failed; private details withheld."}')
        raise SystemExit(1) from None
