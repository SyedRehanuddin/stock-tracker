import { expect, it } from 'vitest';
import { createBrowserAuthClient } from '../src/lib/browser-auth';
import { parseRoute } from '../src/lib/model';
import type { CatalogItem, EntryResponse } from '../src/lib/contracts';

const id = '11111111-1111-4111-8111-111111111111';
const product: CatalogItem = { namespace: 'mock', product_id: 'SIM-ORBIT-MOUSE', display_name: '[SIMULATED] Orbit Gaming Mouse', simulated: true, context: { seller_id: null, delivery_region: null, condition: null } };
const entry: EntryResponse = { subscription_id: id, product, label: 'Desk', created_at: '2026-10-23T00:00:00Z' };
function clientFor(response: (path: string, init: RequestInit) => Response, origin = 'https://localhost:5175') {
  const calls: { path: string; init: RequestInit }[] = [];
  const client = createBrowserAuthClient({ origin: () => origin, transport: async (path, init) => {
    const request = { path: String(path), init: init ?? {} }; calls.push(request);
    return request.path.endsWith('/csrf') ? Response.json({ csrf_token: 'synthetic-proof-' + calls.length }) : response(request.path, request.init);
  } });
  return { client, calls };
}
it('keeps the owner watchlist route separate from the public demo', () => {
  expect(parseRoute('#/account/watchlist')).toEqual({ page: 'personal-watchlist' });
  expect(parseRoute('#/watchlist')).toEqual({ page: 'watchlist' });
  expect(parseRoute('#/account/watchlist?owner=ADMIN')).toEqual({ page: 'not-found' });
});
it('adds, renames and removes through fresh session-bound CSRF with exact bodies', async () => {
  const { client, calls } = clientFor((path, init) => {
    expect(init).toMatchObject({ credentials: 'same-origin', cache: 'no-store', redirect: 'error' });
    expect(new Headers(init.headers).get('Authorization')).toBeNull();
    expect(new Headers(init.headers).get('X-CSRF-Token')).toBe('synthetic-proof-' + (calls.length - 1));
    if (init.method === 'DELETE') return new Response(null, { status: 204 });
    const label = (JSON.parse(String(init.body)) as { label: string | null }).label;
    return Response.json({ ...entry, label }, { status: path === '/api/watchlist' ? 201 : 200 });
  });
  await client.watchlistActions.add(product, ' Desk ');
  await client.watchlistActions.rename(entry, '');
  await client.watchlistActions.remove(id);
  expect(calls.map(c => c.init.method)).toEqual(['GET', 'POST', 'GET', 'PATCH', 'GET', 'DELETE']);
  expect(JSON.parse(String(calls[1].init.body))).toEqual({ namespace: 'mock', product_id: product.product_id, context: product.context, label: 'Desk' });
  expect(JSON.parse(String(calls[3].init.body))).toEqual({ label: null });
  expect(calls[5].path).toBe('/api/watchlist/' + id);
});
it('reads actual catalog and consistent subscription tracking settings', async () => {
  const tracking = { subscription_id: id, status: 'PAUSED', paused: true, interval_seconds: 900, next_check_at: '2026-10-23T00:00:00Z' };
  const { client, calls } = clientFor(path => Response.json(path.endsWith('/tracking') ? tracking : [product]));
  expect(await client.watchlistActions.catalog()).toEqual([product]);
  expect(await client.watchlistActions.settings(id)).toEqual(tracking);
  expect(calls.map(c => c.path)).toEqual(['/api/mock-catalog', `/api/watchlist/${id}/tracking`]);
});
it('rejects oversized catalog payloads before publishing product choices', async () => {
  const { client } = clientFor(() => new Response('[]', {headers:{'Content-Type':'application/json','Content-Length':String(128*1024+1)}}));
  await expect(client.watchlistActions.catalog()).rejects.toMatchObject({kind:'invalid-response'});
});
it('does not dispatch a canceled mutation, even for a valid owned-shaped input', async () => {
  const { client, calls }=clientFor(()=>Response.json(entry)); const controller=new AbortController(); controller.abort();
  await expect(client.watchlistActions.rename(entry,'Label',controller.signal)).rejects.toMatchObject({kind:'canceled'}); expect(calls).toHaveLength(0);
});
it('rejects catalog identity duplicates and malformed responses rather than offering demo fallbacks', async () => {
  for(const data of [[product,product],{items:[product]},[{...product,simulated:false}]]) {
    const {client}=clientFor(()=>Response.json(data));
    await expect(client.watchlistActions.catalog()).rejects.toMatchObject({kind:'invalid-response'});
  }
});
it.each([[401, 'session-expired'], [403, 'csrf'], [404, 'not-found'], [409, 'conflict'], [413, 'validation'], [422, 'validation'], [429, 'rate-limited'], [503, 'uncertain']])('sanitizes watchlist mutation %s without retrying it', async (status, kind) => {
  const { client, calls } = clientFor(() => Response.json({ detail: 'private-marker' }, { status: Number(status), headers: { 'Retry-After': '7' } }));
  const error = await client.watchlistActions.rename(entry, 'Updated').catch((e: unknown) => e);
  expect(error).toMatchObject({ kind }); expect(String(error)).not.toContain('private-marker');
  expect(calls.filter(c => c.init.method === 'PATCH')).toHaveLength(1);
});
it.each(['x'.repeat(121), 'a\u0000b', 'a\u200bb'])('rejects unsupported labels before bootstrap or mutation', async label => {
  const { client, calls } = clientFor(() => Response.json(entry));
  await expect(client.watchlistActions.rename(entry, label)).rejects.toMatchObject({ kind: 'validation' });
  expect(calls).toEqual([]);
});
it('matches backend Unicode code-point label length without UTF-16 truncation', async () => {
  const label = '😀'.repeat(120);
  const { client } = clientFor(() => Response.json({ ...entry, label }));
  expect((await client.watchlistActions.rename(entry, label)).label).toBe(label);
});
it.each(['../settings', id + '?owner=other', 'https://evil.invalid', '%2f', 'SIM-ORBIT-MOUSE'])('rejects an unsafe subscription %s before transport', async unsafe => {
  const { client, calls } = clientFor(() => Response.json({}));
  await expect(client.watchlistActions.remove(unsafe)).rejects.toThrow();
  await expect(client.watchlistActions.settings(unsafe)).rejects.toThrow();
  expect(calls).toEqual([]);
});
it('does not turn a real ASIN or unverified catalog record into a supported add', async () => {
  const { client, calls } = clientFor(() => Response.json(entry));
  await expect(client.watchlistActions.add({ ...product, product_id: 'B0GQTSHLLR' }, '')).rejects.toMatchObject({ kind: 'validation' });
  expect(calls).toEqual([]);
});
it.each(['http://localhost:5175', 'http://127.0.0.1:5175'])('blocks owner mutations over %s before transport', async origin => {
  const { client, calls } = clientFor(() => Response.json(entry), origin);
  await expect(client.watchlistActions.add(product, '')).rejects.toMatchObject({ kind: 'https-required' });
  expect(calls).toEqual([]);
});
it('treats an unconfirmed successful mutation receipt as uncertain', async () => {
  const { client } = clientFor(() => Response.json({ ...entry, subscription_id: '22222222-2222-4222-8222-222222222222' }));
  await expect(client.watchlistActions.rename(entry, 'Updated')).rejects.toMatchObject({ kind: 'uncertain' });
});
it('does not accept a non-204 remove response as confirmed deletion', async () => {
  const { client } = clientFor(() => Response.json({}));
  await expect(client.watchlistActions.remove(id)).rejects.toMatchObject({ kind: 'uncertain' });
});
