import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { expect, it } from 'vitest';

it('dashboard fixture cleanup rejects stale claims and foreign owner graphs before deletion', () => {
  const root=fileURLToPath(new URL('../../',import.meta.url));
  const script=[
    'import time', 'from backend.tests.dashboard_harness import validate_graph',
    "prefix='fictional-browser-ui-'+'b'*32+'-'", "claim={'prefix':prefix,'created':time.time()}",
    "graph={'owners':['owner-a'],'products':['product-a']}",
    "validate_graph(prefix,claim,graph,['owner-a'],{'product-a':['owner-a']})",
    "for proof,owners,products in [({},['owner-a'],{'product-a':['owner-a']}),({**claim,'created':0},['owner-a'],{'product-a':['owner-a']}),(claim,['foreign'],{'product-a':['owner-a']}),(claim,['owner-a'],{'product-a':['foreign']}),(claim,['owner-a'],{'foreign':['owner-a']})]:",
    ' try: validate_graph(prefix,proof,graph,owners,products)',
    ' except ValueError: pass',
    ' else: raise AssertionError("Unproven fixture deletion accepted")',
  ].join('\n');
  const result=spawnSync(root+'.venv/Scripts/python.exe',['-B','-c',script],{cwd:root,encoding:'utf8',windowsHide:true});
  expect(result.status,'No-DB fixture ownership checks must pass').toBe(0);
});
