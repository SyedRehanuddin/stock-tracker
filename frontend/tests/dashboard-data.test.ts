import { describe, expect, it } from 'vitest';
import { createBrowserAuthClient } from '../src/lib/browser-auth';
import { loadDashboard, dashboardSummary, type DashboardData } from '../src/lib/dashboard';
import { watchlistResponse, latestResponse, historyResponse, eventsResponse } from '../src/lib/dashboard-contracts';

const id = (n: number) => '00000000-0000-4000-8000-' + String(n).padStart(12, '0');
const time = (n: number) => `2026-10-20T10:${String(n).padStart(2, '0')}:00Z`;
const entry = (n: number) => ({ subscription_id: id(n), label: null, created_at: time(0), product: { namespace: 'mock', product_id: `SIM-TEST-${n}`, display_name: `[SIMULATED] Test product ${n}`, simulated: true, context: { seller_id: null, delivery_region: null, condition: null } } });
const check = (n: number, availability = 'AVAILABLE') => ({ id: id(100+n), sequence: n, provider_id: 'mock-stock', simulated: true, availability, check_started_at: time(n), check_completed_at: time(n), observed_at: availability === 'UNKNOWN' ? null : time(n), error: availability === 'UNKNOWN' ? { code: 'TIMEOUT', message: 'Simulated result unavailable.', retryable: true } : null, price: null });
const event = { id: id(200), product_id: id(300), event_type: 'RESTOCK', triggering_observation_id: id(102), previous_observation_id: id(101), triggering_sequence: 2, previous_sequence: 1, simulated: true, created_at: time(2) };
const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
function clientFor(transport: typeof fetch) { return createBrowserAuthClient({ origin: () => 'https://localhost:5173', transport }); }

describe('saved dashboard contract validation', () => {
  it('copies nested known fields and preserves null checks and prices', () => {
    expect(watchlistResponse({ items: [{ ...entry(1), unexpected_token: 'omit' }], capacity: 5 })).toEqual({ items: [entry(1)], capacity: 5 });
    expect(latestResponse({ check: null })).toEqual({ check: null });
    expect(latestResponse({ check: { ...check(1), price: { amount: '120.50', currency: 'SIM', simulated: true, private: 'omit' }, token: 'omit' } })).toEqual({ check: { ...check(1), price: { amount: '120.50', currency: 'SIM', simulated: true } } });
  });
  it.each([
    { ...entry(1), subscription_id: 'SIM-TEST-1' }, { ...entry(1), created_at: 'not-a-date' },
    { ...entry(1), product: { ...entry(1).product, simulated: false } },
    { ...entry(1), product: { ...entry(1).product, namespace: 'amazon' } },
    { ...entry(1), product: { ...entry(1).product, context: null } },
  ])('rejects unsafe or unsupported product identities', item => {
    expect(() => watchlistResponse({ items: [item], capacity: 5 })).toThrow();
  });
  it('rejects duplicate subscriptions or oversized payloads instead of skewing totals', () => {
    expect(() => watchlistResponse({ items: [entry(1), entry(1)], capacity: 5 })).toThrow();
    expect(() => watchlistResponse({ items: Array.from({length:101},(_,i)=>entry(i+1)), capacity: 5 })).toThrow();
  });
  it.each([
    { ...check(1), availability: 'IN_STOCK' }, { ...check(1), simulated: false },
    { ...check(1), provider_id: 'live-amazon' }, { ...check(1), sequence: 0 },
    { ...check(1), check_completed_at: 'yesterday' }, { ...check(1), check_completed_at: time(0) },
    { ...check(1), observed_at: time(2) }, { ...check(1), observed_at: null },
    { ...check(1), error: { code: 'TIMEOUT', message: 'Failure', retryable: true } },
    { ...check(1), availability: 'UNKNOWN', error: null },
    { ...check(1), price: { amount: '-1', currency: 'SIM', simulated: true } },
    { ...check(1), price: { amount: '1', currency: 'INR', simulated: false } },
    { ...check(1), price: { amount: 1, currency: 'SIM', simulated: true } },
    { ...check(1, 'UNKNOWN'), error: { code: 'RAW', message: 'Failure', retryable: true } },
  ])('rejects malformed observation without inventing a replacement', observation => {
    expect(() => latestResponse({ check: observation })).toThrow();
  });
  it('preserves unknown failures and cursor evidence without presenting them as unavailable', () => {
    expect(historyResponse({ items: [check(1, 'UNKNOWN')], next_cursor: 'opaque-cursor' })).toEqual({ items: [check(1, 'UNKNOWN')], next_cursor: 'opaque-cursor' });
  });
  it('rejects oversized history pages and duplicate checks', () => {
    expect(() => historyResponse({ items: Array.from({ length: 7 }, (_, i) => check(i+1)), next_cursor: null })).toThrow();
    expect(() => historyResponse({ items: [check(1), check(1)], next_cursor: null })).toThrow();
  });
  it('accepts only adjacent simulated restock evidence', () => {
    expect(eventsResponse({ items: [event], next_cursor: null })).toEqual({ items: [event], next_cursor: null });
    for (const changed of [{ simulated: false }, { event_type: 'PRICE_DROP' }, { triggering_sequence: 4 }, { previous_observation_id: event.triggering_observation_id }, { product_id: 'external-id' }]) {
      expect(() => eventsResponse({ items: [{ ...event, ...changed }], next_cursor: null })).toThrow();
    }
  });
});

describe('owner-only dashboard aggregation', () => {
  it('returns a fresh account as zero with no demo records or child requests', async () => {
    const calls: string[] = [];
    const client = clientFor(async path => { calls.push(String(path)); return json({ items: [], capacity: 5 }); });
    const data = await loadDashboard(client, new AbortController().signal);
    expect(data).toEqual({ entries: [], capacity: 5 });
    expect(calls).toEqual(['/api/watchlist']);
    expect(dashboardSummary(data)).toMatchObject({ total: 0, counts: { AVAILABLE: 0, UNAVAILABLE: 0, UNKNOWN: 0, unchecked: 0 }, lastCheck: null, recentEvents: [] });
  });
  it('uses real saved results, separates unchecked from unknown and reconciles the total', async () => {
    const items = [entry(1), entry(2), entry(3), entry(4)];
    const client = clientFor(async path => {
      const url=String(path);
      if (url === '/api/watchlist') return json({ items, capacity: 5 });
      const number = items.findIndex(item => url.includes(item.subscription_id)) + 1;
      if (url.endsWith('/latest-check')) return json({ check: number === 4 ? null : check(number, ['AVAILABLE', 'UNAVAILABLE', 'UNKNOWN'][number-1]) });
      return json({ items: [], next_cursor: null });
    });
    const data = await loadDashboard(client, new AbortController().signal);
    const summary = dashboardSummary(data);
    expect(summary.counts).toEqual({ AVAILABLE: 1, UNAVAILABLE: 1, UNKNOWN: 1, unchecked: 1 });
    expect(Object.values(summary.counts).reduce((a,b) => a+b, 0)).toBe(summary.total);
    expect(summary.lastCheck).toBe(time(3));
    expect(summary.recentChecks).toHaveLength(3);
    expect(summary.recentEvents).toEqual([]);
  });
  it('fails the whole dashboard on a failed owner read and cancels siblings', async () => {
    const signals: AbortSignal[] = [];
    const client = clientFor(async (path, init) => {
      if (String(path) === '/api/watchlist') return json({ items: [entry(1)], capacity: 5 });
      signals.push(init!.signal!);
      return json({}, 401);
    });
    await expect(loadDashboard(client, new AbortController().signal)).rejects.toMatchObject({ kind: 'session-expired' });
    expect(signals.every(signal => signal.aborted)).toBe(true);
  });
  it('discards a canceled response even when a transport ignores AbortSignal', async () => {
    const controller = new AbortController();
    let resolve!: (response: Response) => void;
    const client = clientFor(async () => new Promise<Response>(done => { resolve = done; }));
    const pending = loadDashboard(client, controller.signal);
    controller.abort(); resolve(json({ items: [], capacity: 5 }));
    await expect(pending).rejects.toMatchObject({ kind: 'canceled' });
  });
  it('bounds fan-out to four subscriptions and preserves watchlist order', async () => {
    const items=Array.from({ length: 9 }, (_, i) => entry(i+1));
    let active=0, maximum=0;
    const client=clientFor(async path => {
      const url=String(path);
      if (url === '/api/watchlist') return json({ items, capacity: 10 });
      active++; maximum=Math.max(maximum,active);
      await new Promise(resolve => setTimeout(resolve, 2)); active--;
      return json(url.endsWith('/latest-check') ? { check: null } : { items: [], next_cursor: null });
    });
    const data=await loadDashboard(client,new AbortController().signal);
    expect(maximum).toBeLessThanOrEqual(12);
    expect(data.entries.map(item => item.subscription_id)).toEqual(items.map(item => item.subscription_id));
  });
  it('deduplicates durable history IDs and labels truncation without inventing lifetime totals', () => {
    const checks=Array.from({ length: 6 }, (_, i) => check(i+1));
    const data={ entries: [{ ...entry(1), latest: checks[5], history: { items: checks, next_cursor: 'older' }, events: { items: [event], next_cursor: 'older-events' } }], capacity: 5 } as DashboardData;
    const summary=dashboardSummary(data);
    expect(summary.recentChecks).toHaveLength(6);
    expect(summary.recentChecks[0].check.id).toBe(check(6).id);
    expect(summary).toMatchObject({ olderChecks: true, olderEvents: true });
    expect(summary.recentEvents).toHaveLength(1);
    expect('totalEvents' in summary).toBe(false);
  });
});

it('accepts existing entries above a reduced current capacity', () => {
  expect(watchlistResponse({items:[entry(1),entry(2)],capacity:1}).items).toHaveLength(2);
});
it('uses Python code-point limits for valid non-BMP product labels', () => {
  const label='😀'.repeat(120);
  expect(watchlistResponse({items:[{...entry(1),label}],capacity:5}).items[0].label).toBe(label);
  expect(()=>watchlistResponse({items:[{...entry(1),label:'😀'.repeat(121)}],capacity:5})).toThrow();
});
