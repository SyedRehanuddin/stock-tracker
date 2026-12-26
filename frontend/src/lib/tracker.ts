import { AuthError } from './browser-auth';
import type { TrackerMethod } from './tracker-paths';

/** One of the two shops of a compared product. */
export interface AtShop {
  asin: string; url: string; price: number | null; list_price: number | null; available: boolean | null; checked_at: string | null; failed_checks: number;
  /** An old price is shown, but never called the cheaper one. */ fresh: boolean; /** The colour or size, when the shop names it. */ chosen: [string, string][];
}
/** With two shops, the code, address, price and stock are those of the better one. Name and photo stay the same. */
export interface Product {
  id: string; asin: string; url: string; name: string | null; image_url: string | null;
  /** The address of the same photo without its background, once it is made. */ cutout: string | null;
  price: number | null; list_price: number | null; available: boolean | null;
  rating: number | null; ratings_count: number | null; checked_at: string | null; failed_checks: number;
  lowest: number | null; highest: number | null; pin: string | null; target: number | null; /** No messages about it. The price is still checked. */ paused: boolean;
  /** The code in the address of its public page, while there is one. */ share: string | null;
  /** Both, the first one first. Empty while it is followed at one shop. */ shops: AtShop[];
  /** Not checked by itself any more, because no message can reach this person. */ stopped: boolean;
  /** It never had a price and never will: the link opens another product or none. */ wrong_link: boolean;
}
export interface Point { checked_at: string; price: number | null; available: boolean }
/** The prices at one shop. */
export interface Line { asin: string; points: Point[] }
/** What the link of the second shop leads to, before the person says that it is the same. */
export interface Match { asin: string; url: string; name: string | null; image_url: string | null; price: number | null; available: boolean | null; chosen: [string, string][]; doubts: string[]; /** On the list as a product of its own. */ followed: boolean }
/** early: too few days to say. none: there is no price now. */
export type PriceKind = 'early' | 'lowest' | 'low' | 'usual' | 'high' | 'none';
export interface GoodPrice { kind: PriceKind; days: number; days_needed: number; usual: number | null; lowest: number | null; highest: number | null; /** Whether it ever cost as much as the crossed-out price. */ list_price_seen: boolean | null; /** A lower price it really had, on `target_days` days. */ target: number | null; target_days: number | null }
export interface Topic { name: string; liked: number; disliked: number; about: string | null }
export interface ShopPrice { name: string; price: number; rating: number | null; ratings: number | null }
/** Read every few days only, so it has its own time. */
export interface More { at: string; topics: Topic[]; shops: ShopPrice[]; versions: { asin: string; price: number }[]; /** Amazon warns that buyers often send it back. */ returned: boolean }
export interface Details {
  checked_at: string | null; photos: string[]; features: string[]; /** Flipkart's text about it. */ about: string | null; specs: [string, string][]; /** People who gave 1, 2, 3, 4 and 5 stars. */ stars: number[] | null;
  bought: number | null; rank: { place: number; name: string } | null; seller: string | null; sellers: number | null; delivery: string[];
  options: { asin: string; name: string }[]; more: More | null; good_price: GoodPrice;
  /** The colour or size of a Flipkart product, when it names it. */ chosen: [string, string][]; /** Clothes and shoes: Flipkart does not say which size this is. */ size_unknown: boolean; /** The product all of this is from. Only the good price is about both shops. */ source: string;
}
/** Something the person bought. usual, lowest and highest come from the prices saved until that day. */
export interface Purchase {
  id: string; asin: string; url: string; name: string | null; image_url: string | null; cutout: string | null; paid: number; bought_at: string;
  usual: number | null; lowest: number | null; highest: number | null; days: number;
  price: number | null; available: boolean | null; checked_at: string | null; /** Until then we say when it gets cheaper. */ follow_until: string | null;
}
export type UpdateKind = 'price' | 'sold-out' | 'back' | 'seller' | 'alert';
export interface Update {
  kind: UpdateKind; at: string; product_id: string | null; name: string | null; before: number | null; after: number | null;
  seller_before: string | null; seller: string | null; text: string | null; /** Where it happened, for a product at two shops. */ shop: string | null; status: 'sent' | 'waiting' | 'not-sent' | null; /** How a message was sent. */ by: ('telegram' | 'email')[];
}
/** A public page: everything anyone with the link may see. */
export interface Shared { product: Product; points: Point[]; details: Details; /** Each shop by itself, when there are two. */ lines: Line[] }
export interface ProductList { items: Product[]; capacity: number; telegram_linked: boolean; email_alerts: boolean; /** Whether this site can send email at all. */ email_ready: boolean }
export interface WatchSettings { pin?: string | null; target?: string | null; paused?: boolean }
/** What a person hears about besides their target and restocks. Quiet hours are whole hours in India, both set or neither. */
export interface AlertChoices { lowest: boolean; big_drop: boolean; new_seller: boolean; weekly: boolean; quiet_from: number | null; quiet_until: number | null }
export type TrackerSend = (method: TrackerMethod, path: string, body?: object, signal?: AbortSignal) => Promise<unknown>;

const id = '[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}';
const unexpected = () => new AuthError('invalid-response', 'Something went wrong on our side. Reload the page and try again.');
const record = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value);
function number(value: unknown): number | null {
  if (value === null) return null;
  const parsed = typeof value === 'string' && value !== '' ? Number(value) : value;
  if (typeof parsed !== 'number' || !Number.isFinite(parsed) || parsed < 0) throw unexpected();
  return parsed;
}
function time(value: unknown): string {
  if (typeof value !== 'string' || Number.isNaN(Date.parse(value))) throw unexpected();
  return value;
}
const words = (value: unknown): string | null => {
  if (value !== null && typeof value !== 'string') throw unexpected();
  return value;
};
const code = /^(?:[A-Z0-9]{10}|itm[a-z0-9]{13}(?:-[A-Z0-9]{16})?)$/;
/** The code alone says which shop a product is from. */
export const shopOf = (asin: string) => asin.startsWith('itm') ? 'Flipkart' as const : 'Amazon' as const;
const address = (asin: string) => shopOf(asin) === 'Flipkart' ? 'https://www.flipkart.com/product/p/' + asin.replace('-', '?pid=') : 'https://www.amazon.in/dp/' + asin;
/** Every code a product is followed under. */
export const codesOf = ({ asin, shops }: Pick<Product, 'asin' | 'shops'>) => shops.length ? shops.map(shop => shop.asin) : [asin];
/** Changes with every check at any of its shops. */
export const checksOf = ({ checked_at, shops }: Pick<Product, 'checked_at' | 'shops'>) => shops.length ? shops.map(shop => shop.checked_at).join() : checked_at;
/** Only the shops' own picture hosts are shown. Anything else falls back to a drawing. */
export function photoUrl(value: string | null): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || !['m.media-amazon.com', 'images-eu.ssl-images-amazon.com', 'rukmini1.flixcart.com', 'rukmini2.flixcart.com', 'rukminim1.flixcart.com', 'rukminim2.flixcart.com'].includes(url.hostname)) return null;
    return url.href.replace(/\._[^/]*_(?=\.(?:jpg|jpeg|png|webp)$)/i, '._SL800_');
  } catch { return null; }
}
const cutoutUrl = (value: unknown): string | null => typeof value === 'string' && /^\/api\/tracker\/cutouts\/[0-9a-f]{22}\.webp$/.test(value) ? value : null;
const shareCode = (value: unknown): string | null => typeof value === 'string' && /^[A-Za-z0-9]{22}$/.test(value) ? value : null;
const chosen = (value: unknown): [string, string][] => listOf(value ?? [], row => { const pair = listOf(row, line); if (pair.length !== 2) throw unexpected(); return [pair[0], pair[1]]; });
const known = (value: unknown): string => { if (typeof value !== 'string' || !code.test(value)) throw unexpected(); return value; };
function atShop(value: unknown): AtShop {
  if (!record(value) || typeof value.fresh !== 'boolean' || value.available !== null && typeof value.available !== 'boolean') throw unexpected();
  const asin = known(value.asin);
  return { asin, url: address(asin), price: number(value.price), list_price: number(value.list_price), available: value.available, checked_at: value.checked_at === null ? null : time(value.checked_at), failed_checks: number(value.failed_checks) ?? 0, fresh: value.fresh, chosen: chosen(value.chosen) };
}
function match(value: unknown): Match {
  if (!record(value) || typeof value.followed !== 'boolean' || value.available !== null && typeof value.available !== 'boolean') throw unexpected();
  const asin = known(value.asin);
  return { asin, url: address(asin), name: words(value.name), image_url: photoUrl(words(value.image_url)), price: number(value.price), available: value.available, chosen: chosen(value.chosen), doubts: listOf(value.doubts, line), followed: value.followed };
}
export function product(value: unknown): Product {
  if (!record(value) || typeof value.id !== 'string' || !new RegExp(`^${id}$`, 'i').test(value.id) || typeof value.asin !== 'string' || !code.test(value.asin) ||
      value.available !== null && typeof value.available !== 'boolean' || typeof value.failed_checks !== 'number') throw unexpected();
  return {
    id: value.id, asin: value.asin, url: address(value.asin), name: words(value.name), image_url: photoUrl(words(value.image_url)), cutout: cutoutUrl(value.cutout),
    price: number(value.price), list_price: number(value.list_price), available: value.available, rating: number(value.rating),
    ratings_count: number(value.ratings_count), checked_at: value.checked_at === null ? null : time(value.checked_at), failed_checks: value.failed_checks,
    lowest: number(value.lowest), highest: number(value.highest), pin: words(value.pin), target: number(value.target), paused: value.paused === true, share: shareCode(value.share), shops: listOf(value.shops ?? [], atShop), stopped: value.stopped === true, wrong_link: value.wrong_link === true,
  };
}
function productList(value: unknown): ProductList {
  if (!record(value) || !Array.isArray(value.items) || typeof value.capacity !== 'number' || typeof value.telegram_linked !== 'boolean') throw unexpected();
  return { items: value.items.map(product), capacity: value.capacity, telegram_linked: value.telegram_linked, email_alerts: value.email_alerts === true, email_ready: value.email_ready === true };
}
function points(value: unknown): Point[] {
  if (!Array.isArray(value)) throw unexpected();
  return value.map(row => {
    if (!record(row) || typeof row.available !== 'boolean') throw unexpected();
    return { checked_at: time(row.checked_at), price: number(row.price), available: row.available };
  });
}
const lines = (value: unknown): Line[] => listOf(value ?? [], row => { if (!record(row)) throw unexpected(); return { asin: known(row.asin), points: points(row.points) }; });
function listOf<T>(value: unknown, read: (row: unknown) => T): T[] {
  if (!Array.isArray(value)) throw unexpected();
  return value.map(read);
}
function line(value: unknown): string {
  if (typeof value !== 'string') throw unexpected();
  return value;
}
function oneOf<T extends string>(value: unknown, known: readonly T[]): T {
  if (!known.includes(value as T)) throw unexpected();
  return value as T;
}
function amount(value: unknown): number {
  const parsed = number(value);
  if (parsed === null) throw unexpected();
  return parsed;
}
function more(value: unknown): More | null {
  if (value === null || value === undefined) return null;
  if (!record(value) || typeof value.returned !== 'boolean') throw unexpected();
  const each = (row: unknown) => { if (!record(row)) throw unexpected(); return row; };
  return {
    at: time(value.at), returned: value.returned,
    topics: listOf(value.topics, entry => { const row = each(entry); return { name: line(row.name), liked: amount(row.liked), disliked: amount(row.disliked), about: words(row.about) }; }),
    shops: listOf(value.shops, entry => { const row = each(entry); return { name: line(row.name), price: amount(row.price), rating: number(row.rating), ratings: number(row.ratings) }; }),
    versions: listOf(value.versions, entry => { const row = each(entry); return { asin: line(row.asin), price: amount(row.price) }; }),
  };
}
function purchase(value: unknown): Purchase {
  if (!record(value) || typeof value.id !== 'string' || !new RegExp(`^${id}$`, 'i').test(value.id) || typeof value.asin !== 'string' || !code.test(value.asin) || value.available !== null && typeof value.available !== 'boolean') throw unexpected();
  const day = (when: unknown) => when === null ? null : time(when);
  return {
    id: value.id, asin: value.asin, url: address(value.asin), name: words(value.name), image_url: photoUrl(words(value.image_url)), cutout: cutoutUrl(value.cutout), paid: amount(value.paid), bought_at: time(value.bought_at),
    usual: number(value.usual), lowest: number(value.lowest), highest: number(value.highest), days: amount(value.days),
    price: number(value.price), available: value.available, checked_at: day(value.checked_at), follow_until: day(value.follow_until),
  };
}
function details(value: unknown): Details {
  if (!record(value) || !record(value.good_price)) throw unexpected();
  const good = value.good_price, stars = value.stars === null ? null : listOf(value.stars, amount), rank = value.rank;
  if (stars && stars.length !== 5 || rank !== null && !record(rank) || good.list_price_seen !== null && typeof good.list_price_seen !== 'boolean') throw unexpected();
  return {
    checked_at: value.checked_at === null ? null : time(value.checked_at), photos: listOf(value.photos, photo => photoUrl(line(photo))).filter(photo => photo !== null),
    features: listOf(value.features, line), about: words(value.about ?? null), specs: listOf(value.specs, row => { const pair = listOf(row, line); if (pair.length !== 2) throw unexpected(); return [pair[0], pair[1]]; }),
    stars, bought: number(value.bought), rank: rank && { place: amount(rank.place), name: line(rank.name) }, seller: words(value.seller), sellers: number(value.sellers),
    delivery: listOf(value.delivery, line), options: listOf(value.options, row => { if (!record(row) || !/^[A-Z0-9]{10}$/.test(line(row.asin))) throw unexpected(); return { asin: line(row.asin), name: line(row.name) }; }),
    chosen: chosen(value.chosen), size_unknown: value.size_unknown === true, source: words(value.source ?? '') ?? '',
    more: more(value.more), good_price: { kind: oneOf(good.kind, ['early', 'lowest', 'low', 'usual', 'high', 'none']), days: amount(good.days), days_needed: amount(good.days_needed), usual: number(good.usual), lowest: number(good.lowest), highest: number(good.highest), list_price_seen: good.list_price_seen, target: number(good.target ?? null), target_days: number(good.target_days ?? null) },
  };
}
function update(value: unknown): Update {
  if (!record(value)) throw unexpected();
  return {
    kind: oneOf(value.kind, ['price', 'sold-out', 'back', 'seller', 'alert']), at: time(value.at), product_id: words(value.product_id), name: words(value.name),
    before: number(value.before), after: number(value.after), seller_before: words(value.seller_before), seller: words(value.seller), text: words(value.text), shop: words(value.shop ?? null),
    status: value.status === null ? null : oneOf(value.status, ['sent', 'waiting', 'not-sent'] as const),
    by: value.by === undefined ? [] : listOf(value.by, way => oneOf(way, ['telegram', 'email'] as const)),
  };
}
function choices(value: unknown): AlertChoices {
  if (!record(value)) throw unexpected();
  const on = (name: string) => { const found = value[name]; if (typeof found !== 'boolean') throw unexpected(); return found; };
  const from = number(value.quiet_from), until = number(value.quiet_until);
  if ((from === null) !== (until === null) || [from, until].some(hour => hour !== null && (!Number.isInteger(hour) || hour > 23))) throw unexpected();
  return { lowest: on('lowest'), big_drop: on('big_drop'), new_seller: on('new_seller'), weekly: on('weekly'), quiet_from: from, quiet_until: until };
}
/** Read without signing in. The product gets a made-up id and no settings, because it is nobody's in particular here. */
export function shared(value: unknown): Shared {
  if (!record(value) || !record(value.product)) throw unexpected();
  const nobody = { id: '00000000-0000-4000-8000-000000000000', failed_checks: 0, pin: null, target: null, paused: false, share: null, stopped: false, wrong_link: false };
  return { product: product({ ...value.product, ...nobody }), points: points(value.points), details: details(value.details), lines: lines(value.lines) };
}
export function createTracker(send: TrackerSend) {
  const at = (watch: string) => '/api/tracker/products/' + watch;
  return {
    list: async (signal?: AbortSignal) => productList(await send('GET', '/api/tracker/products', undefined, signal)),
    history: async (watch: string, signal?: AbortSignal) => points(await send('GET', at(watch) + '/history', undefined, signal)),
    details: async (watch: string, signal?: AbortSignal) => details(await send('GET', at(watch) + '/details', undefined, signal)),
    updates: async (signal?: AbortSignal) => listOf(await send('GET', '/api/tracker/updates', undefined, signal), update),
    add: async (link: string, settings: WatchSettings) => product(await send('POST', '/api/tracker/products', { product: link, ...settings })),
    change: async (watch: string, settings: WatchSettings) => product(await send('PATCH', at(watch), settings)),
    remove: async (watch: string) => { await send('DELETE', at(watch)); },
    check: async (watch: string) => product(await send('POST', at(watch) + '/check')),
    share: async (watch: string) => product(await send('POST', at(watch) + '/share')),
    unshare: async (watch: string) => product(await send('DELETE', at(watch) + '/share')),
    /** Read what the link of the other shop leads to. Nothing changes yet. */
    match: async (watch: string, link: string) => match(await send('POST', at(watch) + '/shops/find', { product: link })),
    join: async (watch: string, asin: string) => product(await send('POST', at(watch) + '/shops', { asin })),
    leave: async (watch: string, asin: string) => product(await send('DELETE', at(watch) + '/shops/' + asin)),
    lines: async (watch: string, signal?: AbortSignal) => lines(await send('GET', at(watch) + '/shops', undefined, signal)),
    buy: async (watch: string, paid: string, asin?: string) => purchase(await send('POST', at(watch) + '/bought', asin ? { paid, asin } : { paid })),
    bought: async (signal?: AbortSignal) => listOf(await send('GET', '/api/tracker/bought', undefined, signal), purchase),
    correct: async (bought: string, paid: string) => purchase(await send('PATCH', '/api/tracker/bought/' + bought, { paid })),
    forget: async (bought: string) => { await send('DELETE', '/api/tracker/bought/' + bought); },
    telegramLink: async () => {
      const value = await send('POST', '/api/tracker/telegram/link');
      if (!record(value) || typeof value.url !== 'string' || !value.url.startsWith('https://t.me/') || typeof value.minutes !== 'number') throw unexpected();
      return { url: value.url, minutes: value.minutes };
    },
    telegramConfirm: async () => {
      const value = await send('POST', '/api/tracker/telegram/confirm');
      if (!record(value) || typeof value.linked !== 'boolean') throw unexpected();
      return value.linked;
    },
    /** False when a link was emailed first, to check that the address is theirs. */
    emailOn: async () => {
      const value = await send('POST', '/api/tracker/email');
      if (!record(value) || typeof value.on !== 'boolean') throw unexpected();
      return value.on;
    },
    emailOff: async () => { await send('DELETE', '/api/tracker/email'); },
    choices: async (signal?: AbortSignal) => choices(await send('GET', '/api/tracker/alerts', undefined, signal)),
    choose: async (change: Partial<AlertChoices>) => choices(await send('PATCH', '/api/tracker/alerts', change)),
    telegramUnlink: async () => { await send('DELETE', '/api/tracker/telegram'); },
  };
}
export type Tracker = ReturnType<typeof createTracker>;
