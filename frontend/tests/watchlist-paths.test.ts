import { expect, it } from 'vitest';
import { watchlistPathAllowed } from '../src/lib/watchlist-paths';
import { normalizeWatchlistLabel, trackingSettingsResponse, catalogResponse } from '../src/lib/watchlist-contracts';
const id = '11111111-1111-4111-8111-111111111111';
it.each([['GET', '/api/watchlist'], ['POST', '/api/watchlist'], ['PATCH', `/api/watchlist/${id}`], ['DELETE', `/api/watchlist/${id}`], ['GET', `/api/watchlist/${id}/tracking`], ['PATCH', `/api/watchlist/${id}/tracking`]])('allows only required watchlist %s %s', (method, path) => {
  expect(watchlistPathAllowed(method, path)).toBe(true);
});
it.each(['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'])('rejects arbitrary path/query variations for %s', method => {
  for (const path of ['/api/watchlist?owner=ADMIN', `/api/watchlist/${id}?owner=other`, `/api/watchlist/${id}/`, `/api/watchlist/${id}/tracking?paused=false`, '/api/watchlist/%2e%2e/settings', '/api/watchlist//'+id, 'https://elsewhere.test/api/watchlist']) expect(watchlistPathAllowed(method, path)).toBe(false);
});
it('does not add detail reads, extra tracking methods, check execution or broad proxy permission', () => {
  expect(watchlistPathAllowed('GET', `/api/watchlist/${id}`)).toBe(false);
  for (const method of ['POST', 'PUT', 'DELETE']) expect(watchlistPathAllowed(method, `/api/watchlist/${id}/tracking`)).toBe(false);
  expect(watchlistPathAllowed('POST', `/api/watchlist/${id}/check`)).toBe(false);
});
it('keeps cleared labels distinct from unsupported control characters', () => {
  expect(normalizeWatchlistLabel('   ')).toBeNull(); expect(normalizeWatchlistLabel(null)).toBeNull();
  expect(normalizeWatchlistLabel('  Desk  ')).toBe('Desk');
  expect(() => normalizeWatchlistLabel('a\u200bb')).toThrow();
});
it('rejects inconsistent pause state, owner IDs, intervals and timezone-free dates', () => {
  const good = { subscription_id: id, status: 'ACTIVE', paused: false, interval_seconds: 900, next_check_at: '2026-10-23T00:00:00Z' };
  expect(trackingSettingsResponse(good, id)).toEqual(good);
  for (const change of [{ subscription_id: '22222222-2222-4222-8222-222222222222' }, { paused: true }, { interval_seconds: 59 }, { interval_seconds: 2147483648 }, { next_check_at: '2026-10-23T00:00:00' }]) expect(() => trackingSettingsResponse({ ...good, ...change }, id)).toThrow();
});
it('rejects malformed or unbounded catalogs instead of fabricating inputs', () => {
  expect(catalogResponse([])).toEqual([]);
  expect(() => catalogResponse({ items: [] })).toThrow();
  expect(() => catalogResponse(Array(101).fill({}))).toThrow();
});
