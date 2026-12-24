import { expect, it } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createBrowserAuthClient } from '../src/lib/browser-auth';
import { TrackingHistory } from '../src/components/TrackingHistory';
import { historyResponse, type TrackingScope } from '../src/lib/tracking-contracts';
import { localTrackingOrigin, trackingPathAllowed } from '../src/lib/tracking-paths';
import { summaryResponse } from '../src/lib/tracking-contracts';
import { point, extrema } from './tracking-fixtures';
import { history, preview, scope, subscription } from './tracking-fixtures';

const client = (transport: typeof fetch, origin = 'https://localhost:5173') => createBrowserAuthClient({ transport, origin: () => origin });
it('uses same-origin cookies and GET only, no bearer proof or browser credential storage', async () => {
  const c = client(async (path, init) => {
    expect(trackingPathAllowed(init?.method, String(path))).toBe(true);
    expect(init).toMatchObject({ method: 'GET', credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy: 'same-origin' });
    expect(init?.body).toBeUndefined(); expect(init?.headers).toEqual({ Accept: 'application/json' });
    return Response.json({ ...preview, items: [scope], next_cursor: null });
  });
  expect((await c.tracking.streams(subscription, 'UNVERIFIED', null)).items).toHaveLength(1);
});
it.each([401, 403, 404, 413, 422, 429, 503])('sanitizes HTTP %s without exposing diagnostics or retrying', async status => {
  let calls = 0;
  const c = client(async () => { calls++; return Response.json({ detail: 'private diagnostic' }, { status, headers: { 'Retry-After': '5' } }); });
  const kinds: Record<number, string> = { 401: 'session-expired', 403: 'csrf', 404: 'not-found', 413: 'history-limit', 422: 'validation', 429: 'rate-limited', 503: 'unavailable' };
  await expect(c.tracking.summary(subscription, scope)).rejects.toMatchObject({ kind: kinds[status] }); expect(calls).toBe(1);
});
it.each(['http://localhost:5173', 'https://app.example.com', 'https://localhost.evil.invalid', 'https://user@localhost:5173'])('blocks non-local secure preview origin %s', async origin => {
  let called = false;
  await expect(client(async () => { called = true; return Response.json({}); }, origin).tracking.summary(subscription, scope)).rejects.toThrow();
  expect(called).toBe(false); expect(localTrackingOrigin(origin)).toBe(false);
});
it.each(['content-length', 'stream'])('enforces 128-KiB response size via %s', async mode => {
  const c = client(async () => new Response(' '.repeat(131073), { headers: { 'content-type': 'application/json', ...(mode === 'content-length' ? { 'content-length': '131073' } : {}) } }));
  await expect(c.tracking.summary(subscription, scope)).rejects.toMatchObject({ kind: 'history-limit' });
});
it.each(['bad json', 'null', '{"preview_only":true}', '{"live_verified":true}'])('rejects invalid JSON contract %s', async body => {
  await expect(client(async () => new Response(body, { headers: { 'content-type': 'application/json' } })).tracking.summary(subscription, scope)).rejects.toMatchObject({ kind: 'invalid-response' });
});
it('cancels stale reads and never dispatches an already aborted request', async () => {
  const controller = new AbortController(); controller.abort();
  await expect(client(async () => { throw new Error('must not dispatch'); }).tracking.summary(subscription, scope, controller.signal)).rejects.toMatchObject({ kind: 'canceled' });
});
it('renders accessible gap-preserving SVG and recorded timestamps, without image requests', () => {
  const points = historyResponse(history, scope).items;
  const html = renderToStaticMarkup(createElement(TrackingHistory, { points, complete: true }));
  expect(html.match(/data-testid="price-segment"/g)).toHaveLength(2);
  expect(html).toContain('Observation details'); expect(html).toContain('2026-10-20T00:02:10Z'); expect(html).not.toContain('<img');
});
it('draws repeated identical prices with one honest value on the chart scale', () => {
  const points = historyResponse({ ...history, items: [point(1, '90'), point(2, '90')] }, scope).items;
  const html = renderToStaticMarkup(createElement(TrackingHistory, { points, complete: true }));
  expect(html.match(/<text x="76"/g)).toHaveLength(1);
});
it('keeps PIN, provider and origin cohorts separate', () => {
  for (const change of [{ mode: 'PIN_SPECIFIC', pin: '700001' }, { provider_id: 'clair' }, { origin: 'OFFLINE_FIXTURE' }, { offer_key: 'b'.repeat(64) }]) expect(() => historyResponse({ ...history, scope: { ...scope, ...change } }, scope)).toThrow();
  expect(() => historyResponse(history, { ...scope, baseline_version: 'new' } as TrackingScope)).toThrow();
});
it.each(['gif', 'avif', 'jpg', 'jpeg', 'webp', 'png'])('accepts backend-approved %s image references as metadata only', extension => {
  const image = `https://m.media-amazon.com/images/I/synthetic!~(image).${extension}`;
  const result = summaryResponse({ ...preview, scope, extrema, snapshot_sequence: 4, latest: { ...point(4), current_price: point(4).price, image_url: image, delivery_evidence_matches_pin: false } }, scope);
  expect(result.latest?.image_url).toBe(image);
});
