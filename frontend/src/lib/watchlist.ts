import type { EntryResponse, TrackingResponse, WatchlistResponse } from './contracts';
import { isSubscriptionId } from './dashboard-contracts';
import { localTrackingOrigin } from './tracking-paths';

export interface ManagedEntry extends EntryResponse { tracking: TrackingResponse }
export interface WatchlistData { entries: ManagedEntry[]; capacity: number }
export function isClairEntry(entry: EntryResponse): boolean {
  return entry.product.namespace === 'amazon-in' && /^PIN:[1-9][0-9]{5}$/.test(entry.product.context.delivery_region ?? '');
}
export function deliveryLabel(entry: EntryResponse): string {
  return entry.product.simulated ? 'Fictional catalog' : isClairEntry(entry)
    ? 'Clair · Delivery PIN '+entry.product.context.delivery_region!.slice(4)
    : 'ASA · General marketplace · Delivery unverified';
}
/** A navigation address, never an API/proxy exception or a browser credential. */
export function privateHistoryAddress(id: string, origin: string): string | null {
  if (!isSubscriptionId(id) || !localTrackingOrigin(origin)) return null;
  return 'https://localhost:8443/clair-private/#subscription='+encodeURIComponent(id);
}
interface Reader {
  watchlist: (signal?: AbortSignal) => Promise<WatchlistResponse>;
  watchlistActions: { settings: (id: string, signal?: AbortSignal) => Promise<TrackingResponse> };
}
/** Saved owner data only. A failed settings read cancels the batch; no partial totals. */
export async function loadWatchlist(client: Reader, signal: AbortSignal): Promise<WatchlistData> {
  const controller = new AbortController(), joined = AbortSignal.any([signal, controller.signal]);
  try {
    const list = await client.watchlist(joined), entries: ManagedEntry[] = [];
    for (let at = 0; at < list.items.length; at += 4) {
      const batch = await Promise.all(list.items.slice(at, at + 4).map(async entry => ({ ...entry, tracking: await client.watchlistActions.settings(entry.subscription_id, joined) })));
      if (joined.aborted) throw new Error('Watchlist read canceled');
      entries.push(...batch);
    }
    if (joined.aborted) throw new Error('Watchlist read canceled');
    return { entries, capacity: list.capacity };
  } finally { controller.abort(); }
}
export const configuredInterval = (seconds: number) => seconds % 3600 === 0 ? `${seconds / 3600} hour${seconds === 3600 ? '' : 's'}` : seconds % 60 === 0 ? `${seconds / 60} minute${seconds === 60 ? '' : 's'}` : `${seconds} seconds`;
