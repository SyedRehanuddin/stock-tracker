import { describe, expect, it } from 'vitest';
import { createBrowserAuthClient } from '../src/lib/browser-auth';

const id = '06f64a44-2504-44f0-8dce-de052dcb1f43';
const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
function fixture(data: unknown, status = 200, origin = 'https://localhost:5173') {
  const calls: { path: string; init: RequestInit }[] = [];
  const client = createBrowserAuthClient({ origin: () => origin, transport: async (path, init) => {
    calls.push({ path: String(path), init: init ?? {} }); return json(data, status);
  } });
  return { client, calls };
}

describe('explicit dashboard cookie reads', () => {
  it('reads an actually empty watchlist without sample fallback or extra fields', async () => {
    const { client, calls } = fixture({ items: [], capacity: 5, access_token: 'discard-me' });
    expect(await client.watchlist()).toEqual({ items: [], capacity: 5 });
    expect(calls).toHaveLength(1);
    expect(calls[0].path).toBe('/api/watchlist');
    expect(calls[0].init).toMatchObject({ method: 'GET', credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy: 'same-origin' });
    expect(new Headers(calls[0].init.headers).has('Authorization')).toBe(false);
    expect(calls[0].init.body).toBeUndefined();
  });
  it('reads bounded latest/history/events only through a subscription UUID', async () => {
    const { client, calls } = fixture({ check: null });
    expect(await client.latest(id)).toEqual({ check: null });
    expect(calls[0].path).toBe(`/api/watchlist/${id}/latest-check`);
    const history = fixture({ items: [], next_cursor: null });
    expect(await history.client.history(id)).toEqual({ items: [], next_cursor: null });
    expect(history.calls[0].path).toBe(`/api/watchlist/${id}/history?limit=6`);
    expect(await history.client.events(id)).toEqual({ items: [], next_cursor: null });
    expect(history.calls[1].path).toBe(`/api/watchlist/${id}/events?limit=6`);
  });
  it.each(['../settings', id + '?owner=other', 'https://elsewhere.test', '%2f', 'SIM-ORBIT-MOUSE', ''])('rejects an unsafe subscription %s before transport', async subscription => {
    const { client, calls } = fixture({});
    await expect(client.latest(subscription)).rejects.toMatchObject({ kind: 'blocked' });
    await expect(client.history(subscription)).rejects.toMatchObject({ kind: 'blocked' });
    await expect(client.events(subscription)).rejects.toMatchObject({ kind: 'blocked' });
    expect(calls).toEqual([]);
  });
  it.each(['http://localhost:5173', 'http://127.0.0.1:5173'])('refuses owner reads over %s', async origin => {
    const { client, calls } = fixture({}, 200, origin);
    await expect(client.watchlist()).rejects.toMatchObject({ kind: 'https-required' });
    expect(calls).toEqual([]);
  });
  it.each([[401, 'session-expired'], [403, 'csrf'], [404, 'unavailable'], [429, 'rate-limited'], [503, 'unavailable']])('sanitizes owner response %s and never retries', async (status, kind) => {
    const { client, calls } = fixture({ detail: 'private-database-value' }, Number(status));
    const error = await client.watchlist().catch((error: unknown) => error);
    expect(error).toMatchObject({ kind });
    expect(String(error)).not.toContain('private-database-value');
    expect(calls).toHaveLength(1);
  });
  it.each([{ items: [], capacity: -1 }, { items: [], capacity: 1.5 }, { items: 'not-an-array', capacity: 5 }, { items: [], capacity: 101 }])('rejects malformed watchlists', async value => {
    await expect(fixture(value).client.watchlist()).rejects.toMatchObject({ kind: 'invalid-response' });
  });
});
