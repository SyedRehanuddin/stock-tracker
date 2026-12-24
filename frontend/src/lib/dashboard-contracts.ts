import type { CatalogItem, EntryResponse, EventsResponse, HistoryResponse, LatestResponse, Observation, RestockEvent, SavedError, SavedPrice, WatchlistResponse } from './contracts';

/** Identity-only Amazon entries and saved mock evidence. Never cache raw JSON. */
const fail = (): never => { throw new Error('Unexpected dashboard response.'); };
const object = (value: unknown): Record<string, unknown> => value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : fail();
export const isSubscriptionId = (value: string) => /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(value);
const uuid = (value: unknown): string => typeof value === 'string' && isSubscriptionId(value) ? value : fail();
const text = (value: unknown, max: number): string => typeof value === 'string' && value.length > 0 && Array.from(value).length <= max ? value : fail();
const nullableText = (value: unknown, max: number) => value === null ? null : text(value, max);
const date = (value: unknown): string => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$/.test(value) && Number.isFinite(Date.parse(value)) ? value : fail();
const integer = (value: unknown, min: number, max = Number.MAX_SAFE_INTEGER): number => typeof value === 'number' && Number.isSafeInteger(value) && value >= min && value <= max ? value : fail();
const simulated = (value: unknown): true => value === true ? true : fail();
const array = (value: unknown, max: number): unknown[] => Array.isArray(value) && value.length <= max ? value : fail();
function product(value: unknown): CatalogItem {
  const row = object(value), context = object(row.context);
  if (row.namespace !== 'mock' || typeof row.product_id !== 'string' || !/^SIM-[A-Z0-9]+(?:-[A-Z0-9]+)*$/.test(row.product_id) || row.product_id.length > 256) return fail();
  return { namespace: 'mock', product_id: row.product_id, display_name: text(row.display_name, 512), simulated: simulated(row.simulated), context: { seller_id: nullableText(context.seller_id, 256), delivery_region: nullableText(context.delivery_region, 256), condition: nullableText(context.condition, 64) } };
}
function entry(value: unknown): EntryResponse {
  const row = object(value);
  const source = object(row.product), context = object(source.context);
  let item: EntryResponse['product'];
  if (source.namespace === 'amazon-in') {
    if (source.simulated !== false || typeof source.product_id !== 'string' || !/^[A-Z0-9]{10}$/.test(source.product_id) ||
        source.display_name !== 'Amazon India · ' + source.product_id || context.seller_id !== null || context.condition !== null ||
        typeof context.delivery_region !== 'string' || !/^(?:PIN:[1-9][0-9]{5}|GENERAL)$/.test(context.delivery_region)) return fail();
    item = { namespace: 'amazon-in', product_id: source.product_id, display_name: source.display_name, simulated: false,
      context: { seller_id: null, condition: null, delivery_region: context.delivery_region } };
  } else item = product(source);
  return { subscription_id: uuid(row.subscription_id), product: item, label: nullableText(row.label, 120), created_at: date(row.created_at) };
}
export { product as catalogItemResponse, entry as entryResponse };
export function watchlistResponse(value: unknown): WatchlistResponse {
  const row = object(value), capacity = integer(row.capacity, 1, 100);
  // Capacity governs new additions, not pre-existing subscriptions after a limit reduction.
  const items = array(row.items, 100).map(entry);
  if (new Set(items.map(item => item.subscription_id)).size !== items.length) return fail();
  return { items, capacity };
}
const errorCodes = ['INVALID_IDENTIFIER', 'UNSUPPORTED_IDENTIFIER', 'PRODUCT_NOT_FOUND', 'TIMEOUT', 'TEMPORARY_FAILURE', 'INVALID_DATA', 'IDENTITY_MISMATCH', 'UNKNOWN_AVAILABILITY', 'STALE_OBSERVATION'];
function savedError(value: unknown): SavedError | null {
  if (value === null) return null;
  const row = object(value);
  if (!errorCodes.includes(String(row.code)) || typeof row.retryable !== 'boolean') return fail();
  return { code: row.code as SavedError['code'], message: text(row.message, 512), retryable: row.retryable };
}
function savedPrice(value: unknown): SavedPrice | null {
  if (value === null) return null;
  const row = object(value);
  if (typeof row.amount !== 'string' || !/^\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(row.amount) || !Number.isFinite(Number(row.amount)) || typeof row.currency !== 'string' || !/^[A-Z]{3}$/.test(row.currency)) return fail();
  return { amount: row.amount, currency: row.currency, simulated: simulated(row.simulated) };
}
function observation(value: unknown): Observation {
  const row = object(value);
  if (row.provider_id !== 'mock-stock' || !['AVAILABLE', 'UNAVAILABLE', 'UNKNOWN'].includes(String(row.availability))) return fail();
  const result: Observation = { id: uuid(row.id), sequence: row.sequence === null ? null : integer(row.sequence, 1), provider_id: 'mock-stock', simulated: simulated(row.simulated), availability: row.availability as Observation['availability'], check_started_at: date(row.check_started_at), check_completed_at: date(row.check_completed_at), observed_at: row.observed_at === null ? null : date(row.observed_at), error: savedError(row.error), price: savedPrice(row.price) };
  if (Date.parse(result.check_started_at) > Date.parse(result.check_completed_at) || result.observed_at && Date.parse(result.observed_at) > Date.parse(result.check_completed_at) || (result.availability === 'UNKNOWN' ? !result.error || result.price !== null : result.error !== null || result.observed_at === null)) return fail();
  return result;
}
export function latestResponse(value: unknown): LatestResponse {
  const row = object(value);
  return { check: row.check === null ? null : observation(row.check) };
}
export function historyResponse(value: unknown): HistoryResponse {
  const row = object(value), items = array(row.items, 6).map(observation);
  if (new Set(items.map(item => item.id)).size !== items.length) return fail();
  return { items, next_cursor: nullableText(row.next_cursor, 512) };
}
function event(value: unknown): RestockEvent {
  const row = object(value);
  if (row.event_type !== 'RESTOCK') return fail();
  const previous = integer(row.previous_sequence, 1), triggering = integer(row.triggering_sequence, 2);
  if (triggering !== previous + 1 || row.previous_observation_id === row.triggering_observation_id) return fail();
  return { id: uuid(row.id), product_id: uuid(row.product_id), event_type: 'RESTOCK', previous_observation_id: uuid(row.previous_observation_id), triggering_observation_id: uuid(row.triggering_observation_id), previous_sequence: previous, triggering_sequence: triggering, simulated: simulated(row.simulated), created_at: date(row.created_at) };
}
export function eventsResponse(value: unknown): EventsResponse {
  const row = object(value), items = array(row.items, 6).map(event);
  if (new Set(items.map(item => item.id)).size !== items.length) return fail();
  return { items, next_cursor: nullableText(row.next_cursor, 512) };
}
