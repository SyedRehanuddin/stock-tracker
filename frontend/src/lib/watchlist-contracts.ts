import type { AddEntry, AmazonEntry, CatalogItem, TrackingPatch, TrackingResponse, WatchlistProduct } from './contracts';
import { catalogItemResponse, isSubscriptionId } from './dashboard-contracts';

const invalid = (): never => { throw new Error('Unsupported watchlist data.'); };
export function normalizeWatchlistLabel(value: unknown): string | null {
  if (value === null) return null;
  if (typeof value !== 'string' || /[\p{Cc}\p{Cf}\p{Cs}]/u.test(value)) return invalid();
  const label = value.trim();
  if (Array.from(label).length > 120) return invalid();
  return label || null;
}
export const catalogIdentity = (product: WatchlistProduct) => JSON.stringify([product.namespace, product.product_id, product.context.seller_id, product.context.delivery_region, product.context.condition]);
/** Local syntax/receipt check only; authoritative URL validation stays on the server. */
export function amazonInputIdentity(input: string): string {
  if (typeof input !== 'string' || input.length > 2048 || /[^\x20-\x7e]/.test(input)) return invalid();
  const value = input.trim();
  if (/^[a-z0-9]{10}$/i.test(value)) return value.toUpperCase();
  if (/[\\ ]/.test(value)) return invalid();
  const url = new URL(value);
  if (url.protocol !== 'https:' || !['amazon.in', 'www.amazon.in', 'm.amazon.in'].includes(url.hostname) ||
      url.username || url.password || url.port || url.pathname.includes('%') || !/^https:\/\/(?:www\.|m\.)?amazon\.in\//i.test(value)) return invalid();
  const match = url.pathname.match(/^\/(?:[A-Za-z0-9][A-Za-z0-9._~-]*\/)?dp\/([a-z0-9]{10})(?:\/ref=[a-z0-9_-]+)?\/?$/i) ??
    url.pathname.match(/^\/gp\/(?:product|aw\/d)\/([a-z0-9]{10})(?:\/ref=[a-z0-9_-]+)?\/?$/i);
  return match ? match[1].toUpperCase() : invalid();
}
export function amazonOnboardingInput(input: string, pin: string, label: unknown): AmazonEntry {
  amazonInputIdentity(input);
  if (!/^[1-9][0-9]{5}$/.test(pin)) return invalid();
  return { input, country: 'in', pin, label: normalizeWatchlistLabel(label) };
}
export function catalogResponse(value: unknown): CatalogItem[] {
  if (!Array.isArray(value) || value.length > 100) return invalid();
  const products = value.map(catalogItemResponse);
  if (new Set(products.map(catalogIdentity)).size !== products.length) return invalid();
  return products;
}
export function addWatchlistInput(value: unknown, label: unknown): Required<AddEntry> {
  const product = catalogItemResponse(value);
  return { namespace: 'mock', product_id: product.product_id, context: product.context, label: normalizeWatchlistLabel(label) };
}
export function trackingSettingsResponse(value: unknown, id: string): TrackingResponse {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return invalid();
  const row = value as Record<string, unknown>;
  if (!isSubscriptionId(id) || row.subscription_id !== id || !['ACTIVE', 'PAUSED'].includes(String(row.status)) ||
      typeof row.paused !== 'boolean' || row.paused !== (row.status === 'PAUSED') ||
      typeof row.interval_seconds !== 'number' || !Number.isInteger(row.interval_seconds) || row.interval_seconds < 60 || row.interval_seconds > 2147483647 ||
      typeof row.next_check_at !== 'string' || !/^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$/.test(row.next_check_at) || !Number.isFinite(Date.parse(row.next_check_at))) return invalid();
  return { subscription_id: id, status: row.status as 'ACTIVE' | 'PAUSED', paused: row.paused, interval_seconds: row.interval_seconds, next_check_at: row.next_check_at };
}

export function trackingPatchInput(value: unknown): TrackingPatch {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return invalid();
  const row=value as Record<string,unknown>, keys=Object.keys(row);
  if (!keys.length || keys.some(key=>!['paused','interval_seconds'].includes(key))) return invalid();
  if ('paused' in row && typeof row.paused!=='boolean') return invalid();
  if ('interval_seconds' in row && (typeof row.interval_seconds!=='number' || !Number.isInteger(row.interval_seconds) || row.interval_seconds<60 || row.interval_seconds>2147483647)) return invalid();
  return {...('paused' in row?{paused:row.paused as boolean}:{}),...('interval_seconds' in row?{interval_seconds:row.interval_seconds as number}:{})};
}
export function trackingChanges(saved:TrackingResponse,paused:boolean,interval:string):TrackingPatch {
  if (typeof paused!=='boolean' || !/^[0-9]{1,10}$/.test(interval.trim())) return invalid();
  const seconds=Number(interval.trim());
  trackingPatchInput({paused,interval_seconds:seconds});
  return {...(paused!==saved.paused?{paused}:{}),...(seconds!==saved.interval_seconds?{interval_seconds:seconds}:{})};
}
