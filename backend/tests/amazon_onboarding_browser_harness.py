"""Guarded browser cleanup for API-created empty Amazon streams; never seed data."""
import json
import re
import sys
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from backend.tests import browser_harness as browser
from backend.tests.dashboard_harness import validate_graph
from backend.tests.watchlist_browser_harness import validate_products
from backend.app.database import migrations as m, models as db
from backend.app.database.base import Base
from backend.app.database.session import build_engine
from backend.app.observations.price_history import EvidenceOrigin, history_scope


def validate_empty_products(products, streams):
    if len(products) > 7:
        raise ValueError('Bounded product set required')
    validate_products([p for p in products if p.simulated])
    real = {p.id: p for p in products if not p.simulated}
    for p in real.values():
        if (p.namespace != 'amazon-in' or p.external_id not in {'B0GQTSHLLR', 'B0DRD8D59Z'}
                or p.display_name != 'Amazon India · ' + p.external_id
                or p.delivery_region not in {'PIN:700001', 'PIN:110001'}
                or p.seller_id is not None or p.condition is not None):
            raise ValueError('Unproven real product')
    if len(streams) != len(real) or {s.product_id for s in streams} != set(real):
        raise ValueError('Exactly one empty stream per real product required')
    for stream in streams:
        history_scope(real[stream.product_id], stream, EvidenceOrigin.UNVERIFIED)
        if stream.provider_id != 'clair' or stream.baseline_version != 'clair-pin-provider-receipt-v1':
            raise ValueError('Foreign comparison baseline')


def run(action, prefix, *, allow_preferences=False):
    if not re.fullmatch(r'fictional-browser-ui-[0-9a-f]{32}-', prefix):
        raise ValueError('Invalid fixture namespace')
    if action in {'preflight', 'finish', 'expire', 'revoke'}:
        return browser.run(action, prefix)
    if action not in {'claim', 'cleanup'}:
        raise ValueError('Invalid fixture action')
    claim_path = m.ROOT / '.local-operations/day21/browser-runs' / (prefix + '.json')
    claim = json.loads(claim_path.read_text(encoding='utf-8'))
    browser.validate_claim(prefix, claim)
    graph_path = m.ROOT / '.local-operations/amazon-onboarding/browser-runs' / (prefix + '.json')
    graph = json.loads(graph_path.read_text(encoding='utf-8')) if graph_path.exists() else None
    target = m.load_target('test', 'application', env_file=m.ROOT / '.env')
    engine = build_engine(target.settings)
    try:
        with Session(engine) as session, session.begin():
            m.assert_permissions(session.connection(), target)
            m.verify_schema(session.connection())
            owners = list(session.scalars(select(db.User.id).where(db.User.email.startswith(prefix))))
            if not 0 <= len(owners) <= 2:
                raise ValueError('Bounded owned accounts required')
            allowed = {'users', 'products', 'user_subscriptions', 'user_settings', 'auth_sessions',
                'password_credentials', 'auth_rate_limits', 'observation_streams'}
            if allow_preferences is True:
                allowed.add('tracking_alert_preferences')
            if any(session.scalar(select(func.count()).select_from(Base.metadata.tables['stocktracker.' + name])) for name in m.TABLES - allowed):
                raise ValueError('Unexpected evidence, job, quota or delivery')
            products = list(session.scalars(select(db.Product)))
            streams = list(session.scalars(select(db.ObservationStream)))
            validate_empty_products(products, streams)
            links = list(session.execute(select(db.UserSubscription.product_id, db.UserSubscription.user_id)))
            if any(owner not in owners for _, owner in links):
                raise ValueError('Foreign owner')
            if allow_preferences is True:
                # Only UI-created preferences on the exact claimed, empty owned
                # Clair graph. Jobs/decisions/outbox remain forbidden above.
                from backend.app.events.tracking_models import TrackingAlertPreference
                preferences = list(session.scalars(select(TrackingAlertPreference)))
                subscriptions = {r.id: r for r in session.scalars(select(db.UserSubscription))}
                stream_products = {r.id: r.product_id for r in streams}
                if len(preferences) > 7 or any(
                    p.recipient_id not in owners or p.subscription_id not in subscriptions
                    or subscriptions[p.subscription_id].user_id != p.recipient_id
                    or subscriptions[p.subscription_id].product_id != p.product_id
                    or stream_products.get(p.stream_id) != p.product_id or p.baseline_sequence != 0
                    for p in preferences):
                    raise ValueError('Foreign alert preference')
            if action == 'claim':
                proven = (set(graph['products']) if graph else set()) | {str(p) for p, _ in links}
                if proven != {str(p.id) for p in products} or graph and not set(graph['owners']) <= {str(o) for o in owners}:
                    raise ValueError('Unclaimed product or changed owners')
                graph_path.parent.mkdir(parents=True, exist_ok=True)
                graph_path.write_text(json.dumps({'owners': [str(o) for o in owners], 'products': sorted(proven)}), encoding='utf-8')
            elif graph is None:
                if products or links or streams:
                    raise ValueError('Missing claim')
            else:
                product_owners = {str(p.id): [] for p in products}
                for p, owner in links:
                    product_owners[str(p)].append(str(owner))
                validate_graph(prefix, claim, graph, [str(o) for o in owners], product_owners)
                session.execute(delete(db.UserSubscription).where(db.UserSubscription.user_id.in_(owners)))
                session.execute(delete(db.UserSettings).where(db.UserSettings.user_id.in_(owners)))
                session.execute(delete(db.ObservationStream).where(db.ObservationStream.product_id.in_([UUID(p) for p in graph['products']])))
                session.execute(delete(db.Product).where(db.Product.id.in_([UUID(p) for p in graph['products']])))
    finally:
        engine.dispose()
    if action == 'cleanup':
        result = browser.run('cleanup', prefix)
        if graph_path.exists():
            graph_path.unlink()
        return result
    return {'ok': True}


if __name__ == '__main__':
    try:
        print(json.dumps(run(sys.argv[1], sys.argv[2])))
    except Exception:
        print('Guarded onboarding fixture rejected cleanup; private details withheld.', file=sys.stderr)
        raise SystemExit(1) from None
