import { isSubscriptionId } from './dashboard-contracts';
import type { EvidenceOrigin } from './tracking-paths';

export interface Money { amount: string; currency: 'INR' }
export interface TrackingScope { stream_id: string; namespace: 'amazon-in'; asin: string; provider_id: string; mode: 'GENERAL' | 'PIN_SPECIFIC'; pin: string | null; offer_key: string; baseline_version: string; origin: EvidenceOrigin }
export interface Extrema { lowest: Money | null; highest: Money | null; price_count: number; observation_count: number }
export interface Point { observation_id: string; sequence: number; availability: 'AVAILABLE' | 'UNAVAILABLE' | 'UNKNOWN'; check_started_at: string; check_completed_at: string; observed_at: string | null; price: Money | null; gap_reason: 'UNKNOWN' | 'MISSING_PRICE' | 'INVALID_EVIDENCE' | null }
export interface Latest extends Point { current_price: Money | null; reference_price: Money | null; reference_price_kind: 'MRP' | 'LIST_PRICE' | null; discount_percentage: string | null; image_url: string | null; rating: string | null; ratings_count: number | null; delivery_evidence_matches_pin: boolean }
export interface Summary { scope: TrackingScope; latest: Latest | null; extrema: Extrema; snapshot_sequence: number }
export interface History { scope: TrackingScope; items: Point[]; extrema: Extrema; snapshot_sequence: number; next_sequence: number | null }
export interface Streams { items: TrackingScope[]; next_cursor: string | null }
const fail = (): never => { throw new Error('Invalid saved tracking evidence.'); };
const obj = (v: unknown): Record<string, unknown> => v !== null && typeof v === 'object' && !Array.isArray(v) ? v as Record<string, unknown> : fail();
const str = (v: unknown, max: number): string => typeof v === 'string' && v.length > 0 && v.length <= max && !Array.from(v).some(c => c.charCodeAt(0) < 32 || c.charCodeAt(0) === 127) ? v : fail();
const int = (v: unknown, min = 0, max = Number.MAX_SAFE_INTEGER): number => typeof v === 'number' && Number.isSafeInteger(v) && v >= min && v <= max ? v : fail();
const uuid = (v: unknown): string => typeof v === 'string' && isSubscriptionId(v) ? v : fail();
const date = (v: unknown): string => typeof v === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(v) && Number.isFinite(Date.parse(v)) ? v : fail();
export function amountUnits(amount: string): bigint { const [whole, fraction = ''] = amount.split('.'); return BigInt(whole) * 1000000n + BigInt(fraction.padEnd(6, '0')); }
const decimal = (v: unknown, max: number): string => typeof v === 'string' && /^(?:0|[1-9]\d{0,12})(?:\.\d{1,6})?$/.test(v) && (max === 1e12 ? amountUnits(v) <= 1000000000000000000n : Number(v) <= max) ? v : fail();
function money(v: unknown): Money | null { if (v == null) return null; const row = obj(v); if (row.currency !== 'INR') return fail(); return { amount: decimal(row.amount, 1e12), currency: 'INR' }; }
export const sameScope = (a: TrackingScope, b: TrackingScope) => (Object.keys(a) as (keyof TrackingScope)[]).every(key => a[key] === b[key]);
function scope(v: unknown): TrackingScope {
  const r = obj(v), pin = r.pin == null ? null : str(r.pin, 6);
  if (r.namespace !== 'amazon-in' || typeof r.asin !== 'string' || !/^[A-Z0-9]{10}$/.test(r.asin) || typeof r.offer_key !== 'string' || !/^[a-f0-9]{64}$/.test(r.offer_key) || !['GENERAL', 'PIN_SPECIFIC'].includes(String(r.mode)) || !['UNVERIFIED', 'OFFLINE_FIXTURE'].includes(String(r.origin)) || (r.mode === 'GENERAL' ? pin !== null : !pin || !/^[1-9]\d{5}$/.test(pin))) return fail();
  return { stream_id: uuid(r.stream_id), namespace: 'amazon-in', asin: r.asin, provider_id: str(r.provider_id, 128), mode: r.mode as TrackingScope['mode'], pin, offer_key: r.offer_key, baseline_version: str(r.baseline_version, 128), origin: r.origin as EvidenceOrigin };
}
function preview(v: unknown) { const r = obj(v); if (r.preview_only !== true || r.live_verified !== false || r.notice !== 'Local saved-evidence preview. Not verified live Amazon tracking.') return fail(); return r; }
function extrema(v: unknown): Extrema {
  const r = obj(v), result = { lowest: money(r.lowest), highest: money(r.highest), price_count: int(r.price_count, 0, 500), observation_count: int(r.observation_count, 0, 500) };
  if (result.price_count > result.observation_count || (result.price_count === 0 ? result.lowest !== null || result.highest !== null : !result.lowest || !result.highest || amountUnits(result.lowest.amount) > amountUnits(result.highest.amount))) return fail();
  return result;
}
function point(v: unknown): Point {
  const r = obj(v);
  if (!['AVAILABLE', 'UNAVAILABLE', 'UNKNOWN'].includes(String(r.availability)) || r.gap_reason != null && !['UNKNOWN', 'MISSING_PRICE', 'INVALID_EVIDENCE'].includes(String(r.gap_reason))) return fail();
  const p: Point = { observation_id: uuid(r.observation_id), sequence: int(r.sequence, 1), availability: r.availability as Point['availability'], check_started_at: date(r.check_started_at), check_completed_at: date(r.check_completed_at), observed_at: r.observed_at == null ? null : date(r.observed_at), price: money(r.price), gap_reason: (r.gap_reason ?? null) as Point['gap_reason'] };
  if (Date.parse(p.check_started_at) > Date.parse(p.check_completed_at) || p.observed_at && (Date.parse(p.observed_at) < Date.parse(p.check_started_at) || Date.parse(p.observed_at) > Date.parse(p.check_completed_at)) || (p.availability === 'UNKNOWN' ? p.price !== null || !['UNKNOWN', 'INVALID_EVIDENCE'].includes(p.gap_reason ?? '') : p.observed_at === null || (p.price === null ? p.gap_reason !== 'MISSING_PRICE' : p.gap_reason !== null))) return fail();
  return p;
}
function latest(v: unknown, s: TrackingScope): Latest | null {
  if (v == null) return null;
  const r = obj(v), p = point(r), current = money(r.current_price), reference = money(r.reference_price);
  if (JSON.stringify(current) !== JSON.stringify(p.price) || typeof r.delivery_evidence_matches_pin !== 'boolean' || (s.mode === 'GENERAL' && r.delivery_evidence_matches_pin) || (s.mode === 'PIN_SPECIFIC' && p.availability !== 'UNKNOWN' && !r.delivery_evidence_matches_pin)) return fail();
  const image = r.image_url == null ? null : str(r.image_url, 2048);
  if (image && (!/^https:\/\/m\.media-amazon\.com\/images\/[A-Za-z0-9/_.!~()*,-]+\.(?:jpg|jpeg|png|webp|gif|avif)$/i.test(image) || image.split('/').some(part => part === '.' || part === '..'))) return fail();
  const kind = r.reference_price_kind ?? null, discount = r.discount_percentage == null ? null : decimal(r.discount_percentage, 100);
  if (reference && (!current || amountUnits(reference.amount) <= 0n || amountUnits(reference.amount) < amountUnits(current.amount) || !['MRP', 'LIST_PRICE'].includes(String(kind))) || !reference && (kind !== null || discount !== null) || discount !== null && (!current || !reference || Math.abs(Number(discount) - (1 - Number(current.amount) / Number(reference.amount)) * 100) > 0.011)) return fail();
  return { ...p, current_price: current, reference_price: reference, reference_price_kind: kind as Latest['reference_price_kind'], discount_percentage: discount, image_url: image, rating: r.rating == null ? null : decimal(r.rating, 5), ratings_count: r.ratings_count == null ? null : int(r.ratings_count), delivery_evidence_matches_pin: r.delivery_evidence_matches_pin };
}
function base(v: unknown, expected: TrackingScope) {
  const r = preview(v), s = scope(r.scope);
  if (!sameScope(s, expected)) return fail();
  return { r, s, e: extrema(r.extrema), snapshot: int(r.snapshot_sequence) };
}
export function streamsResponse(v: unknown, origin: EvidenceOrigin): Streams {
  const r = preview(v); if (!Array.isArray(r.items) || r.items.length > 50) return fail();
  const items = r.items.map(scope);
  if (items.some(s => s.origin !== origin) || new Set(items.map(s => s.stream_id)).size !== items.length) return fail();
  const cursor = r.next_cursor == null ? null : str(r.next_cursor, 1024);
  if (cursor && !/^[A-Za-z0-9_=-]+$/.test(cursor)) return fail();
  return { items, next_cursor: cursor };
}
export function summaryResponse(v: unknown, expected: TrackingScope): Summary {
  const { r, s, e, snapshot } = base(v, expected), l = latest(r.latest, s);
  if (l && l.sequence > snapshot || (e.observation_count === 0) !== (l === null)) return fail();
  return { scope: s, latest: l, extrema: e, snapshot_sequence: snapshot };
}
export function historyResponse(v: unknown, expected: TrackingScope): History {
  const { r, s, e, snapshot } = base(v, expected);
  if (!Array.isArray(r.items) || r.items.length > 100) return fail();
  const items = r.items.map(point), next = r.next_sequence == null ? null : int(r.next_sequence, 1);
  if (items.some((p, i) => p.sequence > snapshot || i > 0 && (p.sequence <= items[i - 1].sequence || Date.parse(p.check_completed_at) < Date.parse(items[i - 1].check_completed_at))) || new Set(items.map(p => p.observation_id)).size !== items.length || items.length > e.observation_count || next !== null && (next !== items.at(-1)?.sequence || next >= snapshot)) return fail();
  return { scope: s, items, extrema: e, snapshot_sequence: snapshot, next_sequence: next };
}

export { money, scope, preview, int, uuid, date, obj, point, extrema };
