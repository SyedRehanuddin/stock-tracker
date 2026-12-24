import { describe, expect, it, vi } from 'vitest';
import { nativeHistory, mergeNative, privatePath, createPrivateClairClient } from '../src/private-clair/client';
import { trackingPathAllowed } from '../src/lib/tracking-paths';
import { watchlistPathAllowed } from '../src/lib/watchlist-paths';
import { privateEntryDenied } from '../dev/clair-isolation';
const id = '11111111-1111-4111-8111-111111111111';
const context = { stream_id: id, asin: 'B0GQTSHLLR', pin: '700001', baseline: 'clair-pin-provider-receipt-v1' };
const empty = { ...context, source_origin: 'NATIVE_HTTPS', automatic_monitoring: false,
  notice: 'Private saved provider receipts; not continuous monitoring or independently verified source freshness.',
  items: [], extrema: { lowest: null, highest: null, price_count: 0, observation_count: 0 }, snapshot_sequence: 0, next_sequence: null };
describe('private native contract', () => {
  it.each(['/clair-private.html','/clair-private/','/src/private-clair/main.tsx','/@fs/C:/project/frontend/clair-private.html','/src/%70rivate-clair/main.tsx','/api/watchlist/'+id+'/clair-private/history'])('ordinary Vite denies private entry %s', path => expect(privateEntryDenied(path)).toBe(true));
  it.each(['/','/src/main.tsx','/api/watchlist','/api/browser/auth/csrf'])('ordinary Vite keeps existing path %s', path => expect(privateEntryDenied(path)).toBe(false));
  it('validates empty native evidence without fabricating prices', () => expect(nativeHistory(empty, context).items).toEqual([]));
  it.each(['OFFLINE_FIXTURE', 'UNVERIFIED', null])('rejects another provenance %s', source_origin => expect(() => nativeHistory({ ...empty, source_origin }, context)).toThrow());
  it.each([{ pin: '110001' }, { asin: 'B0DRD8D59Z' }, { stream_id: 'bad' }, { automatic_monitoring: true }, { snapshot_sequence: 501 }])('rejects changed contracts %j', change => expect(() => nativeHistory({ ...empty, ...change }, context)).toThrow());
  it('rejects cross-context merge', () => expect(() => mergeNative(nativeHistory(empty, context), nativeHistory(empty, context))).toThrow());
  it('constructs exact fixed private read path', () => expect(privatePath(id, context)).toBe(`/api/watchlist/${id}/clair-private/history?stream_id=${id}&limit=100&after_sequence=0`));
  it('blocks insecure/non-loopback before dispatch', async () => {
    const wire = vi.fn();
    const client = createPrivateClairClient(wire, () => 'https://example.invalid');
    await expect(client.history(id, context)).rejects.toThrow(); expect(wire).not.toHaveBeenCalled();
  });
  it('normal frontend allowlists cannot proxy private history', () => {
    expect(trackingPathAllowed('GET', privatePath(id, context))).toBe(false);
    expect(watchlistPathAllowed('GET', privatePath(id, context))).toBe(false);
  });
  it.each([401,403,404,413,422,503])('handles failure %s without sample fallback or retry', async status => {
    const wire = vi.fn(async () => new Response('{}', {status})) as unknown as typeof fetch;
    await expect(createPrivateClairClient(wire, () => 'https://localhost:8443').history(id, context)).rejects.toThrow();
    expect(wire).toHaveBeenCalledTimes(1);
  });
  it('bounds even a successful response and sends no bearer header', async () => {
    const wire = vi.fn(async () => new Response('x'.repeat(128 * 1024 + 1), {headers: {'Content-Type':'application/json'}})) as unknown as typeof fetch;
    await expect(createPrivateClairClient(wire, () => 'https://localhost:8443').history(id, context)).rejects.toThrow();
    expect(vi.mocked(wire).mock.calls[0][1]).toMatchObject({credentials:'same-origin',redirect:'error',cache:'no-store',headers:{Accept:'application/json'}});
    expect(vi.mocked(wire).mock.calls[0][1]?.headers).not.toHaveProperty('Authorization');
  });
});
