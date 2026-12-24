import { expect, it } from 'vitest';
import { loadWatchlist } from '../src/lib/watchlist';
import type { EntryResponse, TrackingResponse } from '../src/lib/contracts';
const make = (n: number): EntryResponse => ({ subscription_id: `11111111-1111-4111-8111-${String(n).padStart(12,'0')}`, label: null, created_at: '2026-10-23T00:00:00Z', product: { namespace: 'mock', product_id: 'SIM-ORBIT-MOUSE', display_name: 'Fictional mouse', simulated: true, context: { seller_id: null, delivery_region: null, condition: null } } });
const settings = (id: string): TrackingResponse => ({ subscription_id: id, status: 'ACTIVE', paused: false, interval_seconds: 900, next_check_at: '2026-10-23T00:00:00Z' });
it('loads an empty owner collection without fixtures or tracking requests', async () => {
  let reads = 0;
  expect(await loadWatchlist({ watchlist: async () => ({ items: [], capacity: 5 }), watchlistActions: { settings: async id => { reads++; return settings(id); } } }, new AbortController().signal)).toEqual({ entries: [], capacity: 5 });
  expect(reads).toBe(0);
});
it('bounds tracking reads to four and retains the owned list order', async () => {
  let active = 0, peak = 0;
  const items = Array.from({ length: 9 }, (_, n) => make(n+1));
  const data = await loadWatchlist({ watchlist: async () => ({ items, capacity: 5 }), watchlistActions: { settings: async id => { active++; peak=Math.max(peak,active); await new Promise(resolve => setTimeout(resolve,1)); active--; return settings(id); } } }, new AbortController().signal);
  expect(peak).toBeLessThanOrEqual(4); expect(data.entries.map(e => e.subscription_id)).toEqual(items.map(e => e.subscription_id));
  expect(data.capacity).toBe(5); expect(data.entries).toHaveLength(9);
});
it('fails the collection rather than showing partial settings/totals', async () => {
  const items = [make(1),make(2)];
  await expect(loadWatchlist({ watchlist: async () => ({ items, capacity: 5 }), watchlistActions: { settings: async id => { if(id===items[1].subscription_id) throw new Error('offline failure'); return settings(id); } } }, new AbortController().signal)).rejects.toThrow('offline failure');
});
