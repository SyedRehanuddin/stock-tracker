import { AuthError, type createBrowserAuthClient } from './browser-auth';
import type { EntryResponse, EventsResponse, HistoryResponse, Observation } from './contracts';

export interface DashboardEntry extends EntryResponse { latest: Observation | null; history: HistoryResponse; events: EventsResponse }
export interface DashboardData { entries: DashboardEntry[]; capacity: number }
type Reader = Pick<ReturnType<typeof createBrowserAuthClient>, 'watchlist' | 'latest' | 'history' | 'events'>;

/** Bounded read fan-out: four subscriptions at a time, three independent reads each.
 * All-or-error prevents partial counters being presented as an account total.
 * Abort the batch on failure, unmount, logout or identity change. Nothing persists.
 */
export async function loadDashboard(client: Reader, signal: AbortSignal): Promise<DashboardData> {
  const batch = new AbortController();
  const combined = AbortSignal.any([signal, batch.signal]);
  const check = () => { if (combined.aborted) throw new AuthError('canceled', 'The dashboard request was canceled.'); };
  try {
    check();
    const list = await client.watchlist(combined);
    check();
    const entries: DashboardEntry[] = new Array(list.items.length);
    let next = 0;
    async function worker() {
      while (next < list.items.length) {
        check();
        const index = next++, entry = list.items[index];
        if (!entry.product.simulated) {
          // The dashboard's evidence endpoints are mock-only. Real receipts are
          // intentionally not published here; an empty read is never source data.
          entries[index] = { ...entry, latest: null, history: { items: [], next_cursor: null }, events: { items: [], next_cursor: null } };
          continue;
        }
        const [latest, history, events] = await Promise.all([client.latest(entry.subscription_id, combined), client.history(entry.subscription_id, combined), client.events(entry.subscription_id, combined)]);
        check();
        entries[index] = { ...entry, latest: latest.check, history, events };
      }
    }
    await Promise.all(Array.from({ length: Math.min(4, list.items.length) }, worker));
    check();
    return { entries, capacity: list.capacity };
  } catch (error) {
    batch.abort();
    throw error;
  }
}
export function dashboardSummary(data: DashboardData) {
  const { entries } = data;
  const counts = { AVAILABLE: 0, UNAVAILABLE: 0, UNKNOWN: 0, unchecked: 0 };
  for (const entry of entries) {
    if (entry.latest) counts[entry.latest.availability]++;
    else counts.unchecked++;
  }
  const checks = entries.flatMap(entry => entry.history.items.map(check => ({ entry, check })));
  // A latest read can race a history read. Merge by durable ID, never synthesize a check.
  for (const entry of entries) if (entry.latest) checks.push({ entry, check: entry.latest });
  const recentChecks = [...new Map(checks.map(item => [item.check.id, item])).values()]
    .sort((a, b) => Date.parse(b.check.check_completed_at) - Date.parse(a.check.check_completed_at) || b.check.id.localeCompare(a.check.id)).slice(0, 6);
  const events = entries.flatMap(entry => entry.events.items.map(event => ({ entry, event })));
  const recentEvents = [...new Map(events.map(item => [item.event.id, item])).values()]
    .sort((a, b) => Date.parse(b.event.created_at) - Date.parse(a.event.created_at) || b.event.id.localeCompare(a.event.id)).slice(0, 6);
  const lastCheck = entries.flatMap(entry => entry.latest ? [entry.latest.check_completed_at] : [])
    .sort((a, b) => Date.parse(b) - Date.parse(a))[0] ?? null;
  return { total: entries.length, counts, recentChecks, recentEvents, lastCheck, olderChecks: entries.some(entry => entry.history.next_cursor !== null), olderEvents: entries.some(entry => entry.events.next_cursor !== null) };
}
