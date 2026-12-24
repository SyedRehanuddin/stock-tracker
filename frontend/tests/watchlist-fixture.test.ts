import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { expect, it } from 'vitest';

it('watchlist cleanup admits only exact catalog products and fresh owner/product proofs', () => {
  const root = fileURLToPath(new URL('../../', import.meta.url));
  const script = [
    'import time', 'from types import SimpleNamespace as Row',
    'from backend.tests.watchlist_browser_harness import validate_products',
    'from backend.tests.dashboard_harness import validate_graph',
    'from backend.app.watchlist.catalog import catalog',
    "p=catalog()[0]", "fields=dict(external_id=p.product_id,namespace='mock',simulated=True,display_name=p.display_name,seller_id=p.context.seller_id,delivery_region=p.context.delivery_region,condition=p.context.condition)",
    'validate_products([Row(**fields)])',
    "for change in [{'namespace':'amazon.in'},{'external_id':'B0GQTSHLLR'},{'simulated':False},{'delivery_region':'foreign'},{'display_name':'changed'}]:",
    ' try: validate_products([Row(**{**fields,**change})])',
    ' except ValueError: pass', ' else: raise AssertionError("Unproven product accepted")',
    "prefix='fictional-browser-ui-'+'c'*32+'-'", "claim={'prefix':prefix,'created':time.time()}", "graph={'owners':['a'],'products':['p']}",
    "validate_graph(prefix,claim,graph,['a'],{'p':[]})", // A confirmed deletion may leave this proven orphan.
    "for proof,owners,products in [({**claim,'created':0},['a'],{'p':[]}), (claim,['foreign'],{'p':['foreign']}),(claim,['a'],{'p':['foreign']}),(claim,['a'],{'unclaimed':[]})]:",
    ' try: validate_graph(prefix,proof,graph,owners,products)',
    ' except ValueError: pass', ' else: raise AssertionError("Unsafe deletion accepted")',
  ].join('\n');
  const result = spawnSync(root + '.venv/Scripts/python.exe', ['-B', '-c', script], { cwd: root, encoding: 'utf8', windowsHide: true });
  expect(result.status, 'Pure fixture guards must pass without connecting to a database').toBe(0);
});
