"""Day 23 browser-only fixture claims and narrow cleanup, never application code."""
import json
import re
import sys
from pathlib import Path
from uuid import UUID

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from backend.tests import browser_harness as browser
from backend.tests.dashboard_harness import validate_graph
from backend.app.database import migrations as m, models as db
from backend.app.database.base import Base
from backend.app.database.session import build_engine
from backend.app.watchlist.catalog import catalog


def validate_products(products):
    expected = {p.product_id:p for p in catalog()}
    for product in products:
        item = expected.get(product.external_id)
        if (item is None or product.namespace != 'mock' or product.simulated is not True
                or product.display_name != item.display_name
                or (product.seller_id,product.delivery_region,product.condition) !=
                   (item.context.seller_id,item.context.delivery_region,item.context.condition)):
            raise ValueError('Unproven product identity.')


def run(action, prefix):
    if not re.fullmatch(r'fictional-browser-ui-[0-9a-f]{32}-',prefix):
        raise ValueError('Invalid fixture namespace.')
    if action in {'preflight','finish','expire','revoke'}:
        return browser.run(action,prefix)
    if action not in {'claim','cleanup'}: raise ValueError('Unsupported fixture action.')
    claim_path = m.ROOT/'.local-operations/day21/browser-runs'/(prefix+'.json')
    claim = json.loads(claim_path.read_text(encoding='utf-8'))
    browser.validate_claim(prefix,claim)
    graph_path = m.ROOT/'.local-operations/day23/browser-runs'/(prefix+'.json')
    graph = json.loads(graph_path.read_text(encoding='utf-8')) if graph_path.exists() else None
    target = m.load_target('test','application',env_file=m.ROOT/'.env')
    engine = build_engine(target.settings)
    try:
        with Session(engine) as session,session.begin():
            m.assert_permissions(session.connection(),target)
            m.verify_schema(session.connection())
            owners = list(session.scalars(select(db.User.id).where(db.User.email.startswith(prefix))))
            if not 0 <= len(owners) <= 2: raise ValueError('Bounded fixture owners required.')
            allowed = {'users','products','user_subscriptions','user_settings','auth_sessions','password_credentials','auth_rate_limits'}
            if any(session.scalar(select(func.count()).select_from(Base.metadata.tables['stocktracker.'+name])) for name in m.TABLES-allowed):
                raise ValueError('Unexpected observations, events, quotas or delivery records.')
            products = list(session.scalars(select(db.Product)))
            validate_products(products)
            links = list(session.execute(select(db.UserSubscription.product_id,db.UserSubscription.user_id)))
            if any(owner not in owners for _,owner in links): raise ValueError('Foreign subscription.')
            if action == 'claim':
                old_products = set(graph['products']) if graph else set()
                if graph and not set(graph['owners']) <= {str(o) for o in owners}:
                    raise ValueError('Fixture owners changed.')
                proven = old_products | {str(p) for p,_ in links}
                if proven != {str(p.id) for p in products}: raise ValueError('Unclaimed product or orphan.')
                graph = {'owners':[str(o) for o in owners],'products':sorted(proven)}
                graph_path.parent.mkdir(parents=True,exist_ok=True)
                graph_path.write_text(json.dumps(graph),encoding='utf-8')
            else:
                if graph is None:
                    if products or links: raise ValueError('Missing product claim.')
                else:
                    product_owners = {str(p.id):[] for p in products}
                    for product,owner in links: product_owners[str(product)].append(str(owner))
                    validate_graph(prefix,claim,graph,[str(o) for o in owners],product_owners)
                    session.execute(delete(db.UserSubscription).where(db.UserSubscription.user_id.in_(owners)))
                    session.execute(delete(db.UserSettings).where(db.UserSettings.user_id.in_(owners)))
                    session.execute(delete(db.Product).where(db.Product.id.in_([UUID(p) for p in graph['products']])))
    finally: engine.dispose()
    if action == 'cleanup':
        result = browser.run('cleanup',prefix)
        if graph_path.exists(): graph_path.unlink()
        return result
    return {'ok':True}


if __name__ == '__main__':
    try: print(json.dumps(run(sys.argv[1],sys.argv[2])))
    except Exception:
        print('Guarded Day 23 fixture failed; private connection details withheld.',file=sys.stderr)
        raise SystemExit(1) from None
