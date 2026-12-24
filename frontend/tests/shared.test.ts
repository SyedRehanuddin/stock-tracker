import { describe, expect, it } from 'vitest';
import { trackerPathAllowed, trackerProxyPattern } from '../src/lib/tracker-paths';
import type { GoodPrice, Product } from '../src/lib/tracker';
import { bigWords, readShared, verdict } from '../src/site/SharedPage';

const code = 'aB3dE5fG7hJ9kL1mN3pQ5r', id = '11111111-2222-4333-8444-555555555555';
const good = { kind: 'low', days: 40, days_needed: 14, usual: '4799.00', lowest: '4299.00', highest: '4999.00', list_price_seen: true };
const product = { asin: 'B0GQTSHLLR', name: 'Earbuds', image_url: null, price: '4599.00', list_price: null, available: true, rating: null, ratings_count: null, checked_at: '2026-12-23T16:14:44Z', lowest: '4299.00', highest: '4999.00' };
const details = { checked_at: null, photos: [], features: [], specs: [], stars: null, bought: null, rank: null, seller: null, sellers: null, delivery: [], options: [], brand: null, path: [], good_price: good };
const answer = (body: unknown, status = 200) => { const calls: [string, RequestInit][] = []; return { calls, transport: (async (path: string, init: RequestInit) => { calls.push([path, init]); return new Response(JSON.stringify(body), { status }); }) as typeof fetch }; };

describe('public page', () => {
  it('reads one product without sending who is looking', async () => {
    const { calls, transport } = answer({ product, points: [], details });
    const found = await readShared(code, undefined, transport);
    expect(found.product).toMatchObject({ name: 'Earbuds', price: 4599, target: null, pin: null, share: null, url: 'https://www.amazon.in/dp/B0GQTSHLLR' });
    expect(calls).toHaveLength(1);
    expect(calls[0][0]).toBe('/api/tracker/shared/' + code);
    expect(calls[0][1]).toMatchObject({ credentials: 'omit', redirect: 'error' });
  });
  it('tells an ended link from a site that did not answer', async () => {
    const odd = answer({});
    for (const bad of ['', 'short', code + 'x', code.slice(1) + '/', '../../auth/me']) await expect(readShared(bad, undefined, odd.transport)).rejects.toMatchObject({ kind: 'not-found' });
    expect(odd.calls).toEqual([]);
    await expect(readShared(code, undefined, answer({}, 404).transport)).rejects.toMatchObject({ kind: 'not-found' });
    await expect(readShared(code, undefined, answer({}, 503).transport)).rejects.toMatchObject({ kind: 'unavailable' });
    await expect(readShared(code, undefined, (() => Promise.reject(new TypeError())) as typeof fetch)).rejects.toMatchObject({ kind: 'unavailable' });
    await expect(readShared(code, undefined, answer({ product }).transport)).rejects.toMatchObject({ kind: 'invalid-response' });
  });
  it('is green only for a good price', () => {
    const seen = (change: object, kind = 'low') => verdict({ ...product, price: 4599, ...change } as unknown as Product, { ...good, kind } as unknown as GoodPrice);
    expect(['lowest', 'low', 'usual', 'high', 'early', 'none'].map(kind => seen({}, kind).tone)).toEqual(['buy', 'buy', 'wait', 'wait', 'none', 'none']);
    expect(seen({}, 'lowest').words).toBe('The lowest price in 40 days.');
    expect(seen({ available: false }).tone).toBe('none');
    expect(seen({ checked_at: null }).words).toBe('The first price is on its way.');
    expect(bigWords({ ...product, price: null, available: false } as unknown as Product)).toBe('Sold out.');
  });
  it('forwards only whole codes', () => {
    const paths: [string, string, boolean][] = [['GET', '/api/tracker/shared/' + code, true], ['POST', '/api/tracker/shared/' + code, false], ['GET', '/api/tracker/shared/' + code.slice(1), false], ['GET', '/api/tracker/shared/', false], ['POST', `/api/tracker/products/${id}/share`, true], ['DELETE', `/api/tracker/products/${id}/share`, true], ['GET', `/api/tracker/products/${id}/share`, false]];
    for (const [method, path, allowed] of paths) { expect(trackerPathAllowed(method, path), method + path).toBe(allowed); if (allowed) expect(path).toMatch(new RegExp(trackerProxyPattern)); }
  });
});
