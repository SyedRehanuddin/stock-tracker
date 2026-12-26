import { answer } from './answer';
import { codesOf, photoUrl, type AtShop, type Line, type Point, type Product, type Shared } from '../lib/tracker';

/** Names, photos, prices and ratings were read from Amazon.in and Flipkart on 24 December 2026. Targets, PIN codes and the price history are samples. */
export const demoDate = '24 December 2026';
const checked = '2026-12-24T16:45:00Z';
const base = { available: true, checked_at: checked, failed_checks: 0, paused: false, cutout: null, share: null, shops: [], stopped: false, wrong_link: false };
type Step = [daysAgo: number, price: number];
/** The answer each product shows in the demo, and the sample target for it as a part of the price. */
type Shown = 'buy' | 'near' | 'wait';
const parts: Record<Shown, number> = { buy: 1.02, near: 0.974, wait: 0.85 };
const samples: { product: Omit<Product, 'lowest' | 'highest' | 'url' | 'id' | 'target'> & { id: string }; shows: Shown; aim?: number; home: number; steps: Step[]; /** The same product at Flipkart, and its own sample history. */ there?: { shop: AtShop; steps: Step[] } }[] = [
  { product: { ...base, id: 'headphones', asin: 'B09XS7JWHH', name: 'Sony WH-1000XM5', image_url: photoUrl('https://m.media-amazon.com/images/I/61O3iMlnJIL._SL1500_.jpg'), price: 23499, list_price: 34990, rating: 4.4, ratings_count: 17649, pin: '110001' }, shows: 'near', home: 0.9,
    steps: [[59, 26990], [50, 24990], [43, 26990], [34, 22990], [28, 21490], [22, 24990], [15, 25990], [7, 23499]] },
  { product: { ...base, id: 'lego', asin: 'B0DHSBBV6R', name: 'LEGO Ferrari SF-24', image_url: photoUrl('https://m.media-amazon.com/images/I/81ajv5zIjfL._SL1500_.jpg'), price: 1924, list_price: 2749, rating: 4.6, ratings_count: 25716, pin: '560001' }, shows: 'buy', home: 0.86,
    steps: [[59, 2199], [48, 2399], [39, 2099], [30, 2249], [21, 1999], [12, 2149], [4, 1924]] },
  { product: { ...base, id: 'watch', asin: 'B000GAYQJ0', name: 'Casio Vintage A158W', image_url: photoUrl('https://m.media-amazon.com/images/I/61ybeKQto8L._SL1440_.jpg'), price: 1894, list_price: 1895, rating: 4.4, ratings_count: 60416, pin: null }, shows: 'wait', aim: 0.88, home: 0.84,
    steps: [[59, 1695], [47, 1795], [36, 1695], [27, 1849], [18, 1749], [9, 1894]] },
  { product: { ...base, id: 'speaker', asin: 'B0CX5B4N1N', name: 'JBL Go 4', image_url: photoUrl('https://m.media-amazon.com/images/I/711IzMtlmkL._SL1500_.jpg'), price: 3299, list_price: 5499, rating: 4.4, ratings_count: 23265, pin: null }, shows: 'buy', aim: 1.06, home: 0.88,
    steps: [[59, 3999], [52, 3799], [41, 3499], [33, 3799], [24, 3999], [13, 3599], [5, 3299]] },
  { product: { ...base, id: 'keyboard', asin: 'B0G2GMN6Y6', name: 'EvoFox Katana S Mini', image_url: photoUrl('https://m.media-amazon.com/images/I/61wdrz1rzKL._SL1500_.jpg'), price: 1599, list_price: 2999, rating: 4.3, ratings_count: 771, pin: null }, shows: 'wait', aim: 0.8, home: 0.87,
    steps: [[59, 1699], [51, 1799], [39, 1599], [31, 1499], [25, 1699], [13, 1599]],
    there: { shop: { asin: 'itm6e0713f41715b-ACCHHYDBRWKWFUFN', url: 'https://www.flipkart.com/product/p/itm6e0713f41715b?pid=ACCHHYDBRWKWFUFN', price: 1599, list_price: 2999, available: true, checked_at: checked, failed_checks: 0, fresh: true, chosen: [] },
      steps: [[59, 1849], [46, 1749], [35, 1699], [21, 1669], [9, 1599]] } },
];
/** Shops ask 4,099 and not 4,100, so a sample target does too. */
const stepOf = (amount: number) => amount >= 10_000 ? 500 : amount >= 1000 ? 50 : 10;
const shopPrice = (amount: number) => { const step = stepOf(amount); return Math.max(1, Math.round(amount / step) * step - 1); };
/** Rounding must not turn "Buy it" into "Almost", so a target on the wrong side of the price is given up for an exact one. */
export function sampleTarget(price: number, shows: Shown, aim = parts[shows]): number {
  const target = shopPrice(price * aim), tone = answer({ price, target, available: true, checked_at: checked }).tone;
  return tone === shows ? target : Math.max(1, shows === 'buy' ? Math.ceil(price) : Math.floor(price * parts[shows]));
}
export const demoProducts: Product[] = samples.map(({ product, shows, aim, there }) => ({
  ...product, shops: there ? [{ ...product, url: 'https://www.amazon.in/dp/' + product.asin, fresh: true, chosen: [] }, there.shop].map(({ asin, url, price, list_price, available, checked_at, failed_checks, fresh, chosen }) => ({ asin, url, price, list_price, available, checked_at, failed_checks, fresh, chosen })) : [], url: 'https://www.amazon.in/dp/' + product.asin, target: sampleTarget(product.price!, shows, aim),
  ...ends(product.id),
}));
/** Counted like the server does it: with two shops, the better price of each moment. */
function ends(id: string) { const prices = demoHistory(id).map(point => point.price!); return { lowest: Math.min(...prices), highest: Math.max(...prices) }; }
/** Four checks a day for 60 days, ending at the real price. */
function pointsFrom(steps: Step[]): Point[] {
  return Array.from({ length: 60 * 4 }, (_, index) => {
    const daysAgo = 59 - Math.floor(index / 4);
    const price = steps.filter(step => step[0] >= daysAgo).at(-1)?.[1] ?? null;
    return { checked_at: new Date(Date.parse(checked) - (60 * 4 - 1 - index) * 6 * 3_600_000).toISOString(), price, available: true };
  });
}
/** With two shops, the better price at each moment. */
export function demoHistory(id: string): Point[] {
  const sample = samples.find(item => item.product.id === id), here = pointsFrom(sample?.steps ?? []), there = sample?.there && pointsFrom(sample.there.steps);
  return there ? here.map((point, index) => point.price! <= there[index].price! ? point : there[index]) : here;
}
export function demoLines(id: string): Line[] {
  const sample = samples.find(item => item.product.id === id);
  return sample?.there ? [{ asin: sample.product.asin, points: pointsFrom(sample.steps) }, { asin: sample.there.shop.asin, points: pointsFrom(sample.there.steps) }] : [];
}
/** On the home page every product starts above its target, so that the first drag changes the answer. */
export const homeProducts: Product[] = demoProducts.map((item, index) => ({ ...item, target: shopPrice(item.price! * samples[index].home) }));

/** Real demo products from the server, with the short names, addresses and sample targets of the demo. */
export function liveDemo(found: Shared[]): Shared[] {
  const known = found.map(({ product }) => samples.find(sample => codesOf(product).includes(sample.product.asin))), planned = known.map(sample => sample?.shows ?? 'wait'), shows = [...planned];
  const sold = found.map(({ product }) => product.price !== null && product.available !== false), count = (tone: Shown) => shows.filter((name, index) => sold[index] && name === tone).length;
  // When the only green one is sold out, another product turns green. So all three colours stay while three products are on sale.
  for (const tone of ['buy', 'near', 'wait'] as const) {
    if (count(tone)) continue;
    const spare = shows.findIndex((name, index) => sold[index] && count(name) > 1);
    if (spare >= 0) shows[spare] = tone;
  }
  return found.map((entry, index) => {
    const { product } = entry, sample = known[index], aim = shows[index] === planned[index] ? sample?.aim : undefined;
    return { ...entry, product: { ...product, id: sample?.product.id ?? product.asin.toLowerCase(), name: sample?.product.name ?? product.name, target: product.price === null ? null : sampleTarget(product.price, shows[index], aim) } };
  });
}
/** A history of one or two checks shows less than the sample does, so the real one takes over after about three days. */
export const enoughForDemo = (found: Shared[]) => found.length > 0 && found.every(({ points }) => points.length > 1 && Date.parse(points.at(-1)!.checked_at) - Date.parse(points[0].checked_at) >= 3 * 86_400_000);
