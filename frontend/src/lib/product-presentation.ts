import { amountUnits, type Latest, type Money } from './tracking-contracts';

export interface MetadataView {
  state: 'FICTIONAL' | 'WITHHELD'; reference: Money | null; referenceKind: 'MRP' | 'LIST_PRICE' | null;
  discount: string | null; rating: string | null; ratingsCount: number | null;
}
function validMoney(value: Money | null): value is Money {
  return value !== null && value.currency === 'INR' && typeof value.amount === 'string' && /^(?:0|[1-9]\d{0,12})(?:\.\d{1,6})?$/.test(value.amount)
    && amountUnits(value.amount) <= 1000000000000000000n;
}
/** Two percentage decimals, exact integer arithmetic and Decimal-compatible half-even rounding. */
export function discountPercent(current: Money | null, reference: Money | null, kind: 'MRP' | 'LIST_PRICE' | null): string | null {
  if (!validMoney(current) || !validMoney(reference) || !['MRP', 'LIST_PRICE'].includes(kind ?? '')) return null;
  const paid = amountUnits(current.amount), base = amountUnits(reference.amount);
  if (base <= 0n || paid > base) return null;
  const numerator = (base - paid) * 10000n, remainder = numerator % base;
  let rounded = numerator / base;
  if (remainder * 2n > base || remainder * 2n === base && rounded % 2n === 1n) rounded++;
  return `${rounded / 100n}.${String(rounded % 100n).padStart(2, '0')}`;
}
/** No source-display authorization exists. Only explicitly synthetic preview metadata is shown.
 * Native title/photo/rating/reference fields stay unavailable even if an unexpected payload supplies them.
 * Image URLs never enter the returned view; URL validation is not display permission.
 */
export function metadataPresentation(origin: 'NATIVE_HTTPS' | 'OFFLINE_FIXTURE' | 'UNVERIFIED', latest: Latest | null): MetadataView {
  const empty: MetadataView = { state: origin === 'OFFLINE_FIXTURE' ? 'FICTIONAL' : 'WITHHELD', reference: null, referenceKind: null, discount: null, rating: null, ratingsCount: null };
  if (origin !== 'OFFLINE_FIXTURE' || latest === null || latest.availability === 'UNKNOWN' || latest.gap_reason === 'INVALID_EVIDENCE') return empty;
  const discount = discountPercent(latest.current_price, latest.reference_price, latest.reference_price_kind);
  const rating = typeof latest.rating === 'string' && /^(?:[0-4](?:\.\d{1,6})?|5(?:\.0{1,6})?)$/.test(latest.rating)
    ? latest.rating.replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '') : null;
  const count = latest.ratings_count !== null && Number.isSafeInteger(latest.ratings_count) && latest.ratings_count >= 0 ? latest.ratings_count : null;
  return { ...empty, reference: discount !== null ? latest.reference_price : null,
    referenceKind: discount !== null ? latest.reference_price_kind : null, discount,
    rating: count === 0 ? null : rating, ratingsCount: count === 0 && rating !== null ? null : count };
}
/** This is the local receipt's age, never an assertion of current Amazon source freshness. */
export function receiptAge(received: string | null, now: number): string {
  if (received === null) return 'No saved receipt';
  const timestamp = Date.parse(received);
  if (!Number.isFinite(timestamp) || !Number.isFinite(now)) return 'Receipt time unavailable';
  const elapsed = now - timestamp;
  if (elapsed < 0) return 'Receipt is ahead of this device clock';
  const minutes = Math.floor(elapsed / 60000), hours = Math.floor(minutes / 60), days = Math.floor(hours / 24);
  const age = days ? `${days} day${days === 1 ? '' : 's'}` : hours ? `${hours} hour${hours === 1 ? '' : 's'}` : minutes ? `${minutes} minute${minutes === 1 ? '' : 's'}` : 'less than a minute';
  return `Received ${age} ago`;
}
