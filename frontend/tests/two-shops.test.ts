import { describe, expect, it } from 'vitest';
import { checksOf, codesOf, createTracker, pinChecked, pinCheckedLink, shared, type AtShop, type Line } from '../src/lib/tracker';
import { trackerPathAllowed, trackerProxyPattern } from '../src/lib/tracker-paths';
import { sentence } from '../src/site/changes';
import { demoLines, demoProducts, liveDemo } from '../src/site/demo-data';
import { apart } from '../src/site/PriceGraph';
import { priceAt, usually, verdict } from '../src/site/two-shops';

const amazon = 'B0G2GMN6Y6', flipkart = 'itm6e0713f41715b-ACCHHYDBRWKWFUFN', id = '11111111-2222-4333-8444-555555555551';
const at = (asin: string, price: number | null, more: Partial<AtShop> = {}): AtShop => ({ asin, url: '', price, list_price: null, available: price !== null, checked_at: '2026-12-25T06:00:00Z', failed_checks: 0, fresh: true, chosen: [], ...more });
const says = (first: AtShop, second: AtShop) => { const { words, best } = verdict([first, second]); return [words, best]; };

describe('which shop to buy from', () => {
  it('names the cheaper one and the difference', () => {
    expect(says(at(amazon, 1000), at(flipkart, 900))).toEqual(['₹100 cheaper at Flipkart.', flipkart]);
    expect(verdict([at(amazon, 1000), at(flipkart, 900)])).toMatchObject({ detail: 'You pay 10% less than at Amazon.', short: '₹100 cheaper at Flipkart than at Amazon.' });
    expect(verdict([at(amazon, 995), at(flipkart, 1000)]).detail).toMatch(/small difference/);
    expect(says(at(amazon, 900), at(flipkart, 900))).toEqual(['The same price at both.', null]);
  });
  it('never calls a sold-out shop, an unread one or an old price the cheaper one', () => {
    expect(says(at(amazon, 1000), at(flipkart, null))).toEqual(['Only at Amazon.', amazon]);
    expect(says(at(amazon, null), at(flipkart, null))).toEqual(['Sold out at both.', null]);
    expect(says(at(amazon, 1000), at(flipkart, null, { available: null, checked_at: null }))).toEqual(['Waiting for Flipkart.', null]);
    const old = verdict([at(amazon, 1000), at(flipkart, 500, { fresh: false, checked_at: '2026-12-20T06:00:00Z' })]);
    expect(old).toMatchObject({ words: '₹1,000 at Amazon.', best: null, short: '' }); expect(old.detail).toMatch(/20 Dec/);
    expect(verdict([at(amazon, 1000, { fresh: false }), at(flipkart, 500, { fresh: false })]).detail).toMatch(/Both prices are more than a day old/);
  });
});
describe('two histories', () => {
  const line = (asin: string, prices: (number | null)[], hours = 24): Line => ({ asin, points: prices.map((price, index) => ({ checked_at: new Date(Date.UTC(2026, 11, 1) + index * hours * 3_600_000).toISOString(), price, available: price !== null })) });
  it('finds the price in force at a moment', () => {
    const one = line(amazon, [100, null, 90]), day = (n: number) => Date.UTC(2026, 11, n);
    expect([day(1) - 1, day(1), day(2) - 1, day(2), day(9)].map(when => priceAt(one, when))).toEqual([undefined, 100, 100, null, 90]);
  });
  it('says which shop was usually cheaper, only from days with both prices', () => {
    expect(usually([line(amazon, [5, 5, 5]), line(flipkart, [4, 4, 4])])).toBe('');
    expect(usually([line(amazon, [5, 5, 5, 5, 5]), line(flipkart, [4, 4, 4, 4, 4])])).toBe('In 4 days of checks, Flipkart was almost always the cheaper one.');
    expect(usually([line(amazon, [5, 5, 5, 3, 5]), line(flipkart, [4, 4, 4, 4, 4])])).toMatch(/Flipkart was usually/);
    expect(usually([line(amazon, [5, 5, 3, 3, 5]), line(flipkart, [4, 4, 4, 4, 4])])).toMatch(/took turns/);
    expect(usually([line(amazon, [4, 4, 4, 5, 5]), line(flipkart, [4, 4, 4, 4, 4])])).toMatch(/mostly asked the same/);
    expect(usually([line(amazon, [null, null, 5, 5, 5]), line(flipkart, [4, 4, 4, 4, 4])])).toBe('');
    expect(usually([])).toBe('');
  });
  it('keeps the labels of the graph apart', () => {
    expect(apart([100], 22)).toEqual([100]); expect(apart([100, 200], 22)).toEqual([100, 200]);
    const [a, b, c] = apart([100, 100, 104], 22);
    expect(Math.abs(b - a)).toBeGreaterThan(21.8); expect(c - Math.max(a, b)).toBeGreaterThan(21.8);
  });
});
it('reads two shops from the server and builds the addresses itself', async () => {
  const calls: unknown[] = [], shop = { price: '900.00', list_price: null, available: true, checked_at: '2026-12-25T06:00:00Z', failed_checks: 0, fresh: true, url: 'https://evil.example/', chosen: [['Colour', 'Pink']] };
  const row = { id, asin: flipkart, url: 'x', name: 'Keyboard', image_url: null, price: '900.00', list_price: null, available: true, rating: null, ratings_count: null, checked_at: shop.checked_at, failed_checks: 0, lowest: null, highest: null, pin: null, target: null, paused: false, share: null, shops: [{ ...shop, asin: amazon }, { ...shop, asin: flipkart }] };
  const tracker = createTracker(async (method, path, body) => { expect(trackerPathAllowed(method, path)).toBe(true); expect(path).toMatch(new RegExp(trackerProxyPattern)); calls.push([method, path.slice(56 + 9), body]);
    return path.endsWith('/find') ? { ...shop, asin: flipkart, name: 'K', image_url: null, doubts: ['Look'], followed: true } : method === 'GET' ? [{ asin: amazon, points: [] }] : row; });
  const joined = await tracker.join(id, flipkart);
  expect(joined.shops.map(one => one.url)).toEqual(['https://www.amazon.in/dp/' + amazon, 'https://www.flipkart.com/product/p/itm6e0713f41715b?pid=ACCHHYDBRWKWFUFN']);
  expect(codesOf(joined)).toEqual([amazon, flipkart]); expect(codesOf({ ...joined, shops: [] })).toEqual([flipkart]); expect(checksOf(joined)).toBe([shop.checked_at, shop.checked_at].join());
  expect(await tracker.match(id, 'link')).toMatchObject({ price: 900, doubts: ['Look'], followed: true, chosen: [['Colour', 'Pink']] });
  expect(await tracker.lines(id)).toEqual([{ asin: amazon, points: [] }]); await tracker.leave(id, flipkart);
  row.shops[0].asin = '../../x'; await expect(tracker.join(id, flipkart)).rejects.toThrow();
  expect(calls.length).toBe(5);
  for (const [method, path] of [['PATCH', `/api/tracker/products/${id}/shops`], ['DELETE', `/api/tracker/products/${id}/shops`], ['DELETE', `/api/tracker/products/${id}/shops/../share`], ['GET', `/api/tracker/products/${id}/shops/find`]]) expect(trackerPathAllowed(method, path)).toBe(false);
});
it('knows in one place where a PIN code works', () => {
  expect([pinChecked(amazon), pinChecked(flipkart), pinCheckedLink('https://dl.flipkart.com/s/x'), pinCheckedLink('')]).toEqual([true, false, false, true]);
});
it('names the shop of a change', () => {
  const row = { at: '', product_id: null, name: null, before: 1000, after: 900, seller_before: null, seller: null, text: null, shop: 'Flipkart', status: null, by: [] };
  expect(sentence({ ...row, kind: 'price' })).toBe('Fell from ₹1,000 to ₹900 at Flipkart'); expect(sentence({ ...row, kind: 'back' })).toBe('Back in stock at Flipkart for ₹900');
  expect(sentence({ ...row, kind: 'alert', text: 'At or below your target price', status: 'sent', by: ['telegram'] })).toBe('Telegram message sent: it reached your target at Flipkart');
});
it('compares one product in the demo, and knows it when the other shop is the cheaper one', () => {
  const keyboard = demoProducts.find(item => item.id === 'keyboard')!;
  expect(keyboard.shops.map(shop => shop.asin)).toEqual([amazon, flipkart]); expect(demoLines('keyboard').map(line => line.points.at(-1)!.price)).toEqual([1599, 1599]); expect(demoLines('watch')).toEqual([]);
  const nobody = { id, failed_checks: 0, pin: null, target: null, paused: false, share: null };
  const [live] = liveDemo([{ product: { ...keyboard, ...nobody, asin: flipkart, price: 1500 }, points: [], lines: [], details: {} as never }]);
  expect(live.product).toMatchObject({ id: 'keyboard', name: 'EvoFox Katana S Mini', asin: flipkart });
  expect(shared).toBeTypeOf('function');
});
