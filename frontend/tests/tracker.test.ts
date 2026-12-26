import { describe, expect, it } from 'vitest';
import { createBrowserAuthClient } from '../src/lib/browser-auth';
import { photoUrl } from '../src/lib/tracker';
import { trackerPathAllowed, trackerProxyPattern } from '../src/lib/tracker-paths';
import { securityHeaders } from '../dev/local-https';

const id = '11111111-2222-4333-8444-555555555555';
const row = { id, asin: 'B0GQTSHLLR', url: 'https://evil.example/', name: 'Earbuds', image_url: 'https://m.media-amazon.com/images/I/51LRQwB1VhL._SL1500_.jpg', price: '4599.00', list_price: null, available: true, rating: '4.2', ratings_count: 3, checked_at: '2026-12-23T16:14:44.237723Z', failed_checks: 0, lowest: '4599.00', highest: '4599.00', pin: null, target: '4099.00' };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
function client(answer: (path: string, init: RequestInit) => Response, origin = 'https://localhost:5173') {
  const calls: { path: string; init: RequestInit }[] = [];
  const transport = (async (path: string, init: RequestInit) => { calls.push({ path, init }); return path.endsWith('/csrf') ? json({ csrf_token: 'proof' }) : answer(path, init); }) as typeof fetch;
  return { tracker: createBrowserAuthClient({ transport, origin: () => origin }).tracker, calls };
}
describe('tracker client', () => {
  it('pauses the messages of one product', async () => {
    const { tracker, calls } = client(() => json({ ...row, paused: true }));
    expect((await tracker.change(id, { paused: true })).paused).toBe(true);
    expect(calls.at(-1)!.init.body).toBe('{"paused":true}');
    expect((await client(() => json({ items: [row], capacity: 5, telegram_linked: false })).tracker.list()).items[0].paused).toBe(false);
  });
  it('reads products and turns amounts into numbers', async () => {
    const { tracker, calls } = client(() => json({ items: [row], capacity: 5, telegram_linked: false }));
    const list = await tracker.list();
    expect(list.items[0]).toMatchObject({ price: 4599, target: 4099, rating: 4.2, url: 'https://www.amazon.in/dp/B0GQTSHLLR' });
    expect(calls).toHaveLength(1);
  });
  it('sends the security proof with every change and accepts an empty delete answer', async () => {
    const { tracker, calls } = client((_, init) => init.method === 'DELETE' ? new Response(null, { status: 204 }) : json(row));
    await tracker.change(id, { target: '4099' });
    await tracker.remove(id);
    expect(calls.map(call => call.init.method)).toEqual(['GET', 'PATCH', 'GET', 'DELETE']);
    expect(calls[1].init.headers).toMatchObject({ 'X-CSRF-Token': 'proof', 'Content-Type': 'application/json' });
    expect(calls[1].init.body).toBe('{"target":"4099"}');
  });
  it('shows the message written by the server', async () => {
    const { tracker } = client(() => json({ detail: 'You’re already watching this product.' }, 409));
    await expect(tracker.add('B0GQTSHLLR', {})).rejects.toMatchObject({ kind: 'conflict', message: 'You’re already watching this product.' });
    await expect(client(() => json({ detail: [{ msg: 'internal' }] }, 422)).tracker.add('x', {})).rejects.toMatchObject({ kind: 'validation', message: 'Please check what you typed.' });
    await expect(client(() => json({}, 401)).tracker.list()).rejects.toMatchObject({ kind: 'session-expired' });
  });
  it('refuses unexpected answers, foreign links and plain http', async () => {
    await expect(client(() => json({ items: [{ ...row, price: 'cheap' }], capacity: 5, telegram_linked: false })).tracker.list()).rejects.toMatchObject({ kind: 'invalid-response' });
    await expect(client(() => json({ url: 'https://example.com/x', minutes: 15 })).tracker.telegramLink()).rejects.toMatchObject({ kind: 'invalid-response' });
    const insecure = client(() => json({}), 'http://localhost:5173');
    await expect(insecure.tracker.list()).rejects.toMatchObject({ kind: 'https-required' });
    expect(insecure.calls).toHaveLength(0);
  });
  const good = { kind: 'usual', days: 20, days_needed: 14, usual: '4599.00', lowest: '4299.00', highest: '4999.00', list_price_seen: false };
  const full = { checked_at: row.checked_at, photos: [row.image_url, 'https://evil.example/a.jpg'], features: ['Loud'], specs: [['Colour', 'Black']], stars: [1, 0, 2, 3, 4], bought: 6000, rank: { place: 21, name: 'Headphones' }, seller: null, sellers: 1, delivery: [], options: [{ asin: 'B0GQTNXDYM', name: 'Gray' }], brand: null, path: [], good_price: good };
  it('reads the full details and drops pictures from elsewhere', async () => {
    const { tracker, calls } = client(() => json(full));
    expect(await tracker.details(id)).toMatchObject({ photos: ['https://m.media-amazon.com/images/I/51LRQwB1VhL._SL800_.jpg'], specs: [['Colour', 'Black']], rank: { place: 21 }, good_price: { usual: 4599, list_price_seen: false } });
    expect(calls[0].path).toBe(`/api/tracker/products/${id}/details`);
    for (const wrong of [{ stars: [1, 2] }, { specs: [['one']] }, { options: [{ asin: '../x', name: 'x' }] }, { good_price: { ...good, kind: 'great' } }, { features: 'Loud' }])
      await expect(client(() => json({ ...full, ...wrong })).tracker.details(id)).rejects.toMatchObject({ kind: 'invalid-response' });
  });
  it('reads what changed', async () => {
    const change = { kind: 'price', at: row.checked_at, product_id: id, name: 'Earbuds', before: '4799.00', after: '4599.00', seller_before: null, seller: null, text: null, shop: null, status: null };
    expect(await client(() => json([change])).tracker.updates()).toEqual([{ ...change, before: 4799, after: 4599, by: [] }]);
    await expect(client(() => json([{ ...change, kind: 'gift' }])).tracker.updates()).rejects.toMatchObject({ kind: 'invalid-response' });
  });
  it('forwards only known operations', () => {
    const paths: [string, string, boolean][] = [['GET', '/api/tracker/products', true], ['GET', `/api/tracker/products/${id}/details`, true], ['POST', `/api/tracker/products/${id}/details`, false], ['GET', '/api/tracker/updates', true], ['DELETE', '/api/tracker/updates', false], ['POST', '/api/tracker/email', true], ['DELETE', '/api/tracker/email', true], ['GET', '/api/tracker/email', false], ['POST', `/api/tracker/products/${id}/check`, true], ['PUT', '/api/tracker/products', false], ['GET', '/api/tracker/products?user=1', false], ['DELETE', '/api/tracker/telegram', true], ['GET', `/api/tracker/products/${id}/../x`, false]];
    for (const [method, path, allowed] of paths) { expect(trackerPathAllowed(method, path)).toBe(allowed); if (allowed) expect(path).toMatch(new RegExp(trackerProxyPattern)); }
  });
  it('takes a cut-out only from its own address', async () => {
    const made = '/api/tracker/cutouts/0123456789abcdef012345.webp', read = (cutout: unknown) => client(() => json({ items: [{ ...row, cutout }], capacity: 5, telegram_linked: true })).tracker.list().then(list => list.items[0].cutout);
    expect(await read(made)).toBe(made);
    for (const wrong of [undefined, null, 5, 'https://evil.example' + made, made + '?x', '//evil.example/a.webp', made.replace('webp', 'svg')]) expect(await read(wrong)).toBeNull();
    expect(trackerPathAllowed('GET', made)).toBe(true); expect(made).toMatch(new RegExp(trackerProxyPattern));
  });
  it('shows pictures only from Amazon', () => {
    expect(photoUrl(row.image_url)).toBe('https://m.media-amazon.com/images/I/51LRQwB1VhL._SL800_.jpg');
    expect(photoUrl('https://m.media-amazon.com.evil.example/a.jpg')).toBeNull();
    expect(photoUrl('javascript:alert(1)')).toBeNull();
    expect(securityHeaders('n', 'https://localhost:5173')['Content-Security-Policy']).toContain("img-src 'self' data: https://m.media-amazon.com https://images-eu.ssl-images-amazon.com;");
  });
});
