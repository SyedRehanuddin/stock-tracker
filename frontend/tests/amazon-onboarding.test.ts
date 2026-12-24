import { describe, expect, it } from 'vitest';
import { amazonOnboardingInput } from '../src/lib/watchlist-contracts';
import { entryResponse } from '../src/lib/dashboard-contracts';
import { watchlistPathAllowed } from '../src/lib/watchlist-paths';
import { createBrowserAuthClient } from '../src/lib/browser-auth';
import { loadDashboard, dashboardSummary } from '../src/lib/dashboard';

describe('dormant Amazon onboarding', () => {
  it('retains exact input and PIN, using canonical identity only for receipt validation', () => {
    expect(amazonOnboardingInput('https://www.amazon.in/dp/b0gqtshllr', '700001', '')).toEqual({
      input: 'https://www.amazon.in/dp/b0gqtshllr', country: 'in', pin: '700001', label: null,
    });
  });
  it.each(['http://amazon.in/dp/B0GQTSHLLR', 'https://amazon.in.evil/dp/B0GQTSHLLR', 'https://user@amazon.in/dp/B0GQTSHLLR', 'https://amazon.in/dp/%42B0GQTSHLLR', 'bad'])('rejects unsafe input %s', value => {
    expect(() => amazonOnboardingInput(value, '700001', null)).toThrow();
  });
  it.each(['000001', '70000', '７００００１', '700001 '])('rejects invalid PIN %s', pin => {
    expect(() => amazonOnboardingInput('B0GQTSHLLR', pin, null)).toThrow();
  });
  it('accepts an identity-only non-simulated entry without inventing source data', () => {
    const value = { subscription_id: '11111111-1111-4111-8111-111111111111', label: null, created_at: '2026-10-24T00:00:00Z',
      product: { namespace: 'amazon-in', product_id: 'B0GQTSHLLR', display_name: 'Amazon India · B0GQTSHLLR', simulated: false,
        context: { seller_id: null, condition: null, delivery_region: 'PIN:700001' }, price: 12 } };
    expect(entryResponse(value).product).not.toHaveProperty('price');
    expect(() => entryResponse({ ...value, product: { ...value.product, simulated: true } })).toThrow();
    expect(entryResponse({ ...value, product: { ...value.product, context: { ...value.product.context, delivery_region: 'GENERAL' } } }).product.context.delivery_region).toBe('GENERAL');
  });
  it('permits only the exact POST route', () => {
    expect(watchlistPathAllowed('POST', '/api/watchlist/amazon')).toBe(true);
    for (const method of ['GET', 'PUT', 'PATCH', 'DELETE']) expect(watchlistPathAllowed(method, '/api/watchlist/amazon')).toBe(false);
    for (const path of ['/api/watchlist/amazon/', '/api/watchlist/amazon?provider=clair', '/api/watchlist/amazon/check']) expect(watchlistPathAllowed('POST', path)).toBe(false);
  });
});

const entry = { subscription_id: '11111111-1111-4111-8111-111111111111', label: null, created_at: '2026-10-24T00:00:00Z',
  product: { namespace: 'amazon-in', product_id: 'B0GQTSHLLR', display_name: 'Amazon India · B0GQTSHLLR', simulated: false,
    context: { seller_id: null, condition: null, delivery_region: 'PIN:700001' } } };
it('uses a fresh cookie CSRF proof and checks the exact canonical add receipt', async () => {
  const calls: {path: string; init: RequestInit}[] = [];
  const client = createBrowserAuthClient({ origin: () => 'https://localhost:5175', transport: async (path, init = {}) => {
    calls.push({path: String(path), init});
    return Response.json(String(path).endsWith('/csrf') ? {csrf_token: 'synthetic-proof'} : entry, {status: init.method === 'POST' ? 201 : 200});
  }});
  expect(await client.watchlistActions.addAmazon('b0gqtshllr', '700001', '')).toEqual(entry);
  expect(calls.map(c => c.path)).toEqual(['/api/browser/auth/csrf', '/api/watchlist/amazon']);
  expect(calls[1].init).toMatchObject({credentials:'same-origin', cache:'no-store', redirect:'error'});
  expect(new Headers(calls[1].init.headers).get('X-CSRF-Token')).toBe('synthetic-proof');
  expect(new Headers(calls[1].init.headers).get('Authorization')).toBeNull();
  expect(JSON.parse(String(calls[1].init.body))).toEqual({input:'b0gqtshllr', country:'in', pin:'700001', label:null});
});
it.each([
  {...entry, product:{...entry.product, product_id:'B0DRD8D59Z', display_name:'Amazon India · B0DRD8D59Z'}},
  {...entry, product:{...entry.product, context:{...entry.product.context, delivery_region:'PIN:110001'}}},
  {...entry, label:'not requested'},
])('treats a mismatched successful receipt as uncertain without replay', async value => {
  let posts = 0;
  const client = createBrowserAuthClient({origin:()=> 'https://localhost:5175', transport:async (path,init) => {
    if (init?.method === 'POST') posts++;
    return Response.json(String(path).endsWith('/csrf') ? {csrf_token:'synthetic'} : value, {status:init?.method === 'POST'?201:200});
  }});
  await expect(client.watchlistActions.addAmazon('B0GQTSHLLR','700001',null)).rejects.toMatchObject({kind:'uncertain'});
  expect(posts).toBe(1);
});
it('does not substitute mock observation reads for a real identity on the dashboard', async () => {
  const calls:string[]=[];
  const client=createBrowserAuthClient({origin:()=> 'https://localhost:5175', transport:async path=> {
    calls.push(String(path)); return Response.json({items:[entry],capacity:5});
  }});
  const data=await loadDashboard(client,new AbortController().signal);
  expect(calls).toEqual(['/api/watchlist']);
  expect(dashboardSummary(data)).toMatchObject({total:1,counts:{unchecked:1,AVAILABLE:0,UNAVAILABLE:0,UNKNOWN:0},lastCheck:null});
});
