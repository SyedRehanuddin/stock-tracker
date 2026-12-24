import { describe, expect, it } from 'vitest';
import { trackingPath, trackingPathAllowed } from '../src/lib/tracking-paths';
import { historyResponse, summaryResponse, streamsResponse } from '../src/lib/tracking-contracts';
import { chartSegments, mergeHistory, matchSnapshot, formatINR } from '../src/lib/tracking';

import { subscription, scope, preview, point, extrema, history } from './tracking-fixtures';

describe('tracking allowlist', () => {
  it('allows only bounded read contracts, explicit origin and canonical query order', () => {
    const path = trackingPath(subscription, 'streams', 'UNVERIFIED');
    expect(trackingPathAllowed('GET', path)).toBe(true);
    for (const method of ['POST', 'PATCH', 'DELETE']) expect(trackingPathAllowed(method, path)).toBe(false);
    for (const suffix of ['&owner=admin', '&tracking_preview=true', '&origin=LIVE', '&cursor=bad%0A', '#x']) expect(trackingPathAllowed('GET', path + suffix)).toBe(false);
    expect(() => trackingPath(subscription, 'price-history', 'LIVE' as never, scope.stream_id)).toThrow();
    expect(() => trackingPath(subscription, 'price-history', 'UNVERIFIED', scope.stream_id, { limit: 101 })).toThrow();
  });
});
describe('tracking response contracts', () => {
  it('requires explicit non-live provenance, exact context and safe metadata', () => {
    expect(streamsResponse({ ...preview, items: [scope], next_cursor: null }, 'UNVERIFIED').items).toHaveLength(1);
    expect(historyResponse(history, scope).items).toHaveLength(4);
    for (const patch of [{ live_verified: true }, { preview_only: false }, { scope: { ...scope, pin: '700001' } }, { scope: { ...scope, origin: 'OFFLINE_FIXTURE' } }]) expect(() => historyResponse({ ...history, ...patch }, scope)).toThrow();
    expect(() => historyResponse({ ...history, items: [point(2), point(1)] }, scope)).toThrow();
    expect(() => historyResponse({ ...history, items: [{ ...point(), sequence: Number.MAX_SAFE_INTEGER + 1 }] }, scope)).toThrow();
    expect(() => historyResponse({ ...history, items: [point(1, '-1')] }, scope)).toThrow();
  });
  it('accepts omitted nullable summary fields without inventing metadata', () => {
    const result = summaryResponse({ ...preview, scope, extrema: { price_count: 0, observation_count: 0 }, snapshot_sequence: 0 }, scope);
    expect(result.latest).toBeNull(); expect(result.extrema.lowest).toBeNull();
    expect(() => summaryResponse({ ...preview, scope, extrema, snapshot_sequence: 4, latest: { ...point(4), current_price: point(4).price, image_url: 'https://evil.invalid/image.jpg', delivery_evidence_matches_pin: false } }, scope)).toThrow();
  });
  it('rejects contradictory prices, availability and timestamps', () => {
    for (const patch of [{ availability: 'UNKNOWN' }, { gap_reason: 'INVALID_EVIDENCE' }, { observed_at: null }, { check_completed_at: '2020-01-01T00:00:00Z' }]) expect(() => historyResponse({ ...history, items: [{ ...point(), ...patch }] }, scope)).toThrow();
  });
});
describe('snapshot and chart continuity', () => {
  it('never connects across unknown, missing price or skipped sequence', () => {
    const page = historyResponse(history, scope);
    expect(chartSegments(page.items).map(segment => segment.map(p => p.sequence))).toEqual([[1], [3, 4]]);
    expect(chartSegments([page.items[0], page.items[3]]).map(s => s.length)).toEqual([1, 1]);
  });
  it('rejects changing snapshots, contexts, extrema and replayed pages', () => {
    const first = historyResponse({ ...history, items: history.items.slice(0, 2), next_sequence: 2 }, scope);
    const next = historyResponse({ ...history, items: history.items.slice(2) }, scope);
    expect(mergeHistory(first, next).items).toHaveLength(4);
    for (const patch of [{ snapshot_sequence: 5 }, { scope: { ...next.scope, baseline_version: 'other' } }, { extrema: { ...next.extrema, price_count: 2 } }, { items: first.items }]) expect(() => mergeHistory(first, { ...next, ...patch })).toThrow();
  });
  it('rejects terminal partial snapshots and preserves zero versus missing prices', () => {
    const page = historyResponse(history, scope);
    const summary = summaryResponse({ ...preview, scope, extrema, snapshot_sequence: 4, latest: { ...point(4, '100'), current_price: point(4, '100').price, delivery_evidence_matches_pin: false } }, scope);
    expect(() => matchSnapshot(summary, page)).not.toThrow();
    expect(() => matchSnapshot(summary, { ...page, items: page.items.slice(0, 2) })).toThrow();
    expect(formatINR({ amount: '0' })).toBe('₹0.00'); expect(formatINR(null)).toBe('Not recorded');
    expect(formatINR({ amount: '3896.000000' })).toBe('₹3,896.00');
  });
  it('preserves six decimal INR precision near the contract maximum', () => {
    expect(formatINR({ amount: '999999999999.999999' })).toBe('₹9,99,99,99,99,999.999999');
    expect(() => historyResponse({ ...history, items: [point(1, '1000000000000.000001')] }, scope)).toThrow();
    const first = point(1, '999999999999.999998'), last = point(2, '999999999999.999999');
    const e = { lowest: first.price, highest: last.price, price_count: 2, observation_count: 2 };
    const s = summaryResponse({ ...preview, scope, extrema: e, snapshot_sequence: 2, latest: { ...last, current_price: last.price, delivery_evidence_matches_pin: false } }, scope);
    const h = historyResponse({ ...preview, scope, extrema: e, snapshot_sequence: 2, next_sequence: null, items: [first, last] }, scope);
    expect(() => matchSnapshot(s, h)).not.toThrow();
    expect(() => matchSnapshot(s, { ...h, items: [{ ...h.items[0], price: h.items[1].price }, h.items[1]] })).toThrow();
  });
});
