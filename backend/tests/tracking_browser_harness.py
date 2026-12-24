"""Guarded synthetic R6B browser fixtures. Dedicated test DB; never an API."""
import json
import re
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from backend.tests import browser_harness as browser
from backend.app.database import migrations as m, models as db
from backend.app.database.session import build_engine
from backend.app.observations.tracking import save_observation, tracking_product
from backend.app.providers import (AmazonTrackingScope, Availability, ComparisonContext, CustomerRating,
    ErrorCode, OfferContext, Price, ProductIdentity, ProductImage, ProductMetadata, ProviderError,
    ReferencePrice, ReferencePriceKind, StockResult, TrackingMode)


def run(action, prefix):
    if not re.fullmatch(r'fictional-browser-ui-[0-9a-f]{32}-', prefix):
        raise ValueError('Invalid fixture namespace.')
    if action in {'preflight', 'finish', 'expire', 'revoke'}:
        return browser.run(action, prefix)
    claim_path = m.ROOT / '.local-operations/day21/browser-runs' / (prefix + '.json')
    claim = json.loads(claim_path.read_text(encoding='utf-8'))
    browser.validate_claim(prefix, claim)
    graph_path = m.ROOT / '.local-operations/r6b/browser-runs' / (prefix + '.json')
    if action == 'cleanup' and not graph_path.exists():
        return browser.run('cleanup', prefix)
    target = m.load_target('test', 'application', env_file=m.ROOT / '.env')
    engine = build_engine(target.settings)
    try:
        with Session(engine) as session, session.begin():
            m.assert_permissions(session.connection(), target)
            m.verify_schema(session.connection())
            users = list(session.scalars(select(db.User).where(db.User.email.startswith(prefix)).order_by(db.User.created_at, db.User.id)))
            if not 1 <= len(users) <= 2:
                raise ValueError('Bounded owned fixture accounts required.')
            if action == 'seed':
                if graph_path.exists() or session.scalar(select(db.Product.id).limit(1)) is not None:
                    raise ValueError('Refuse to overwrite an existing graph.')
                scope = AmazonTrackingScope(TrackingMode.GENERAL)
                context = OfferContext(tracking=scope)
                identity = ProductIdentity('amazon-in', 'B0R6BTEST1')
                product = tracking_product(identity, context, 'Synthetic offline browser fixture')
                session.add(product); session.flush()
                subscription = db.UserSubscription(user_id=users[0].id, product_id=product.id)
                session.add(subscription); session.flush()
                streams = []
                # 105 points exercise the real 100-point page boundary, with explicit gaps.
                for provider, count in [('synthetic-r6b-general', 105), ('synthetic-r6b-other', 3)]:
                    for i in range(count):
                        started = datetime(2026, 10, 20, tzinfo=UTC) + timedelta(minutes=i)
                        state = (Availability.UNKNOWN if i in {1, 4, 90} else Availability.UNAVAILABLE if i == 2 else Availability.AVAILABLE) if count > 3 else Availability.AVAILABLE
                        price = Price(Decimal(4000 - i if count > 3 else 9000), 'INR', False) if state == Availability.AVAILABLE else None
                        value = StockResult(identity=identity, context=context, provider_id=provider, simulated=False,
                            availability=state, price=price, product_name=None if state == Availability.UNKNOWN else 'Synthetic browser evidence',
                            check_started_at=started, check_completed_at=started + timedelta(seconds=10),
                            observed_at=None if state == Availability.UNKNOWN else started + timedelta(seconds=5),
                            error=ProviderError(ErrorCode.TIMEOUT, 'Synthetic timeout', True) if state == Availability.UNKNOWN else None,
                            comparison=ComparisonContext(provider, scope, None, 'synthetic-browser-v1'),
                            metadata=ProductMetadata(image=ProductImage('https://m.media-amazon.com/images/I/synthetic-not-for-display.jpg'),
                                reference_price=ReferencePrice(Price(Decimal('5000'), 'INR', False), ReferencePriceKind.MRP),
                                rating=CustomerRating(Decimal('4.2'), 12)) if price and count > 3 else None)
                        row = save_observation(session, product.id, value)
                        if row.stream_id not in streams: streams.append(row.stream_id)
                graph = {'owners': [str(u.id) for u in users], 'product': str(product.id), 'subscription': str(subscription.id), 'streams': [str(s) for s in streams]}
                graph_path.parent.mkdir(parents=True, exist_ok=True)
                with graph_path.open('x', encoding='utf-8') as stream: json.dump(graph, stream)
                result = {'ok': True, 'subscription': str(subscription.id), 'streams': [str(s) for s in streams]}
            elif action == 'cleanup':
                graph = json.loads(graph_path.read_text(encoding='utf-8'))
                if not set(graph['owners']) <= {str(u.id) for u in users}: raise ValueError('Owner graph changed.')
                product = session.get(db.Product, UUID(graph['product']))
                if product is None or product.namespace != 'amazon-in' or product.external_id != 'B0R6BTEST1' or product.simulated:
                    raise ValueError('Product graph changed.')
                subscriptions = list(session.scalars(select(db.UserSubscription).where(db.UserSubscription.product_id == product.id)))
                streams = list(session.scalars(select(db.ObservationStream).where(db.ObservationStream.product_id == product.id)))
                if len(subscriptions) != 1 or str(subscriptions[0].id) != graph['subscription'] or subscriptions[0].user_id != users[0].id or set(graph['streams']) != {str(s.id) for s in streams}:
                    raise ValueError('Subscription/stream graph changed.')
                if any(s.provider_id not in {'synthetic-r6b-general', 'synthetic-r6b-other'} or s.baseline_version != 'synthetic-browser-v1' for s in streams): raise ValueError('Foreign evidence.')
                if session.scalar(select(func.count()).select_from(db.StockCheckAttempt).where(db.StockCheckAttempt.product_id == product.id, db.StockCheckAttempt.real_job_id.is_not(None))): raise ValueError('Unexpected execution jobs.')
                session.execute(delete(db.StockCheckAttempt).where(db.StockCheckAttempt.product_id == product.id))
                session.execute(delete(db.UserSubscription).where(db.UserSubscription.id == subscriptions[0].id))
                session.execute(delete(db.ObservationStream).where(db.ObservationStream.product_id == product.id))
                session.execute(delete(db.Product).where(db.Product.id == product.id))
                result = {'ok': True}
            else:
                raise ValueError('Unsupported fixture action.')
        if action == 'cleanup':
            result = browser.run('cleanup', prefix)
            graph_path.unlink()
        return result
    finally:
        engine.dispose()


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3: raise ValueError('Expected action and run prefix.')
        print(json.dumps(run(*sys.argv[1:])))
    except Exception:
        print('{"ok": false, "error": "Guarded tracking fixture failed; private details withheld."}')
        raise SystemExit(1) from None
