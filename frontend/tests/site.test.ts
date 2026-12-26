import { describe, expect, it } from 'vitest';
import { answer, byCloseness, inr, lift, readAmount, ruler, shortName, tidy, summary, when } from '../src/site/answer';
import { demoHistory, demoProducts, enoughForDemo, liveDemo, sampleTarget } from '../src/site/demo-data';
import { readDemo } from '../src/site/source';
import { distance, movement, sorted } from '../src/site/list';
import { sparkLine } from '../src/site/Spark';
import { needsAccount, siteRoute } from '../src/site/route';

const seen = { price: 4599, target: 4099, available: true, checked_at: '2026-12-23T16:00:00Z' };
describe('the answer', () => {
  it('lifts the photo as the target comes closer', () => {
    const at = (target: number | null, more = {}) => lift({ price: 1000, target, available: true, checked_at: seen.checked_at, ...more });
    expect([at(700), at(400)]).toEqual(Array(2).fill('translateY(12.0px) scale(0.920)'));
    expect(at(850)).toBe('translateY(6.0px) scale(0.960)');
    // Only what can be bought now stands forward.
    expect([at(1000), at(1200)]).toEqual(Array(2).fill('scale(1.08)'));
    expect([at(1200, { available: false }), at(900, { price: null }), at(null)]).toEqual([undefined, undefined, undefined]);
  });
  it('follows price, target and stock', () => {
    expect(answer(seen)).toMatchObject({ tone: 'wait', words: 'Not yet.', detail: 'It is ₹500 above your target.' });
    expect(answer({ ...seen, target: 4399 }).tone).toBe('near');
    expect(answer({ ...seen, target: 4599 })).toMatchObject({ tone: 'buy', words: 'Buy it.' });
    expect(answer({ ...seen, target: 4599, available: false }).words).toBe('Sold out.');
    const hours = (n: number) => new Date(Date.now() - n * 3_600_000).toISOString();
    expect(answer({ ...seen, target: 4599, stopped: true, checked_at: hours(1) }).words).toBe('Buy it.'); // Just looked at by hand.
    expect(answer({ ...seen, target: 4599, stopped: true, checked_at: hours(50) })).toMatchObject({ tone: 'none', words: 'Old price.' });
    expect(answer({ ...seen, target: 4599, stopped: false, checked_at: hours(50) }).words).toBe('Buy it.');
    expect(answer({ ...seen, price: null, available: false, target: 4599, stopped: true, checked_at: hours(50) }).detail).toMatch(/^It was sold out on /);
    expect(summary([{ ...seen, target: 4599, stopped: true, checked_at: hours(50) }]).words).toBe('Checks have stopped.');
    expect([when({ ...seen, available: true }), when({ ...seen, available: false })]).toEqual(['today', 'last price']);
    expect(answer({ ...seen, target: null }).words).toBe('Your call.');
    expect(answer({ ...seen, price: null, available: null, checked_at: null }).words).toBe('Checking.');
    expect(answer({ ...seen, price: null, available: null, checked_at: null, failed_checks: 1 })).toMatchObject({ tone: 'none', words: 'No price.' });
  });
  it('sorts and sums up a list', () => {
    const far = { ...seen, target: 3000 }, hit = { ...seen, target: 5000 }, open = { ...seen, target: null }, gone = { ...seen, available: false };
    expect([gone, open, far, hit, seen].sort(byCloseness)).toEqual([hit, seen, far, open, gone]);
    expect(summary([far, hit]).words).toBe('One to buy today.');
    expect(summary([far]).words).toBe('Nothing to buy today.');
    expect(summary([gone]).words).toBe('Waiting for prices.');
  });
});
describe('the list', () => {
  const item = { ...seen, lowest: 4099, highest: 4999 };
  it('says how far a price is from its target', () => {
    expect(distance(item)).toBe('₹500 above your target. It has to drop 11%.');
    expect(distance({ ...item, price: 100000, target: 99999 })).toBe('₹1 above your target. It has to drop less than 1%.');
    expect(distance({ ...item, price: 100000, target: 1 })).toBe('₹99,999 above your target. It has to drop 99%.');
    expect(distance({ ...item, target: 4599 })).toBe('It is exactly at your target.');
    expect(distance({ ...item, price: null, available: false })).toBe('You get a message when it is back in stock.');
  });
  it('says where the price stands among the saved ones', () => {
    expect(movement(item)).toBe('8% below its highest');
    expect(movement({ ...item, highest: 4600 })).toBe('Just below its highest');
    expect(movement({ ...item, price: 4999 })).toBe('At its highest');
    expect(movement({ ...item, lowest: 4599, highest: 4599 })).toBe('No change yet');
    expect(movement({ ...item, price: null, available: false })).toBe('Sold out now');
  });
  it('sorts, with sold out products last', () => {
    const gone = { ...item, price: null, available: false }, cheap = { ...item, price: 99, target: 50, highest: 99 }, fallen = { ...item, price: 9000, target: 1000, highest: 20000 }, all = [gone, item, cheap, fallen];
    expect(sorted(all, 'cheapest')).toEqual([cheap, item, fallen, gone]);
    expect(sorted(all, 'drop')).toEqual([fallen, item, cheap, gone]);
    expect(sorted(all, 'newest')).toEqual([fallen, cheap, item, gone]);
    expect(sorted(all, 'closest')).toEqual([item, cheap, fallen, gone]);
  });
  it('draws a gap while sold out and leaves out a target that would flatten the line', () => {
    const at = (hour: number, price: number | null) => ({ checked_at: `2026-12-23T${String(hour).padStart(2, '0')}:00:00Z`, price, available: price !== null });
    expect(sparkLine([], 100)).toBeNull();
    expect(sparkLine([at(1, null)], 100)).toBeNull();
    expect(sparkLine([at(1, 500)], 400)).toMatchObject({ path: 'M100.00 7.0', goal: 57, now: 7 });
    expect(sparkLine([at(0, 500), at(5, null), at(8, 400), at(10, 400)], 450)).toMatchObject({ path: 'M0.00 7.0H50.00M80.00 57.0H100.00V57.0', goal: 32, now: 57 });
    expect(sparkLine([at(1, 100000)], 99999)).toMatchObject({ now: expect.closeTo(32, 0), goal: expect.closeTo(32, 0) });
    expect(sparkLine([at(0, 500), at(1, 499)], 100)!.goal).toBeNull();
    expect(sparkLine([at(0, 500), at(1, null)], null)).toMatchObject({ now: null, stopped: [100, 32] });
    expect(sparkLine([at(0, 500), at(5, null), at(10, null)], null)).toMatchObject({ now: null, stopped: [50, 32] });
    expect(sparkLine([at(0, 500), at(5, null), at(10, 500)], null)!.stopped).toBeNull();
  });
});
describe('the ruler', () => {
  it.each([[4599, 4099], [1599, 1399], [51599, 46999], [99, 80], [7, null], [1234567, 1000000]])('reaches %s from target %s', (price, target) => {
    const scale = ruler(price, [target]);
    const values = Array.from({ length: scale.high - scale.low + 1 }, (_, n) => scale.value(scale.low + n));
    expect(values).toContain(price);
    expect(values.every(value => value > 0)).toBe(true);
    expect(values).toEqual([...values].sort((a, b) => a - b));
    expect(values.length).toBeLessThan(120);
    expect(scale.percent(price)).toBeGreaterThan(20);
  });
});
describe('words and amounts', () => {
  it('reads typed amounts', () => {
    expect(['4,099', '₹4099', ' 4099.50 ', 'Rs. 4099'].map(readAmount)).toEqual([4099, 4099, 4099.5, 4099]);
    expect(['', '0', 'abc', '-5', '4099.999'].map(readAmount)).toEqual([null, null, null, null, null]);
    expect(inr(51599)).toBe('₹51,599'); expect(inr(4599.5)).toBe('₹4,599.50');
  });
  it('shortens Amazon names', () => {
    expect(shortName({ asin: 'B0G2GMN6Y6', name: 'EvoFox Katana S Mini Wired Mechanical Keyboard | Hot-Swappable Silent Red Switches' })).toBe('EvoFox Katana S Mini Wired Mechanical Keyboard');
    expect(shortName({ asin: 'B0D4NLSP87', name: 'Patriot Memory Viper Venom DDR5 RAM 32GB (2X16GB) 6000MT/s' })).toBe('Patriot Memory Viper Venom DDR5 RAM 32GB');
    expect(shortName({ asin: 'B0G2GKKDB7', name: 'EvoFox Katana S Mini Wired Mechanical Keyboard | Red Switches (White)' })).toBe('EvoFox Katana S Mini Wired Mechanical Keyboard, White');
    expect(shortName({ asin: 'B0GQTSHLLR', name: 'Boat Cable Black (Black)' })).toBe('Boat Cable Black');
    expect(shortName({ asin: 'B0GQTSHLLR', name: 'Boat Cable (Pack of 2)' })).toBe('Boat Cable');
    expect(shortName({ asin: 'B0D4NLSP87', name: null })).toBe('Amazon product B0D4NLSP87');
  });
});
describe('demo and addresses', () => {
  it('ends every sample history at the real price', () => {
    for (const product of demoProducts) {
      const points = demoHistory(product.id), prices = points.map(point => point.price!);
      expect(points).toHaveLength(240); expect(prices.at(-1)).toBe(product.price); expect(prices).not.toContain(null);
      expect([Math.min(...prices), Math.max(...prices)]).toEqual([product.lowest, product.highest]);
    }
  });
  it('shows real demo prices only after three days of them', async () => {
    const at = (hours: number) => new Date(Date.parse('2026-12-25T00:00:00Z') + hours * 3_600_000).toISOString();
    const entry = (hours: number) => ({ product: { ...demoProducts[1], id: 'x', name: 'LEGO Speed Champions Ferrari SF-24 F1 Race Car 77242', price: 2000, target: null }, points: [0, hours].map(hour => ({ checked_at: at(hour), price: 2000, available: true })), details: {} }) as never;
    expect([[], [entry(8)], [entry(72), entry(8)], [entry(72)]].map(enoughForDemo)).toEqual([false, false, false, true]);
    const sold = entry(72) as { product: object };
    const live = (price: number | null, n: number) => ({ ...sold, product: { ...sold.product, asin: demoProducts[n].asin, price, available: price !== null } }) as never;
    const tones = (prices: (number | null)[]) => new Set(liveDemo(prices.map(live)).map(({ product }) => answer(product).tone));
    // All three colours show at any price, also when the green ones are sold out.
    for (const price of [61, 95, 199, 1000, 1999, 9999, 10_250, 60_123]) expect(tones(Array(5).fill(price)), String(price)).toEqual(new Set(['buy', 'near', 'wait']));
    expect(tones([23499, null, 1894, null, 1599])).toEqual(new Set(['buy', 'near', 'wait', 'none']));
    expect(tones([null, 1924, null, 3299, 1599])).toEqual(new Set(['buy', 'near', 'wait', 'none']));
    expect(new Set(demoProducts.map(item => answer(item).tone))).toEqual(new Set(['buy', 'near', 'wait']));
    expect(sampleTarget(1924, 'buy')).toBe(1949);
    expect(liveDemo([entry(72)])[0].product).toMatchObject({ id: 'lego', name: 'LEGO Ferrari SF-24', price: 2000 });
    const answers = [async () => new Response('[]'), async () => new Response('no', { status: 503 }), async () => { throw new Error('asleep'); }, async () => new Response('[{"odd":1}]')];
    for (const answer of answers) expect(await readDemo(new AbortController().signal, answer as typeof fetch)).toEqual([]);
  });
  it('knows its pages', () => {
    expect(siteRoute('')).toEqual({ page: 'home' }); expect(siteRoute('#/demo/lego')).toEqual({ page: 'demo-product', id: 'lego' });
    expect(siteRoute('#/products/../x').page).toBe('missing'); expect(siteRoute('#/live').page).toBe('products');
    expect(siteRoute('#/forgot').page).toBe('forgot'); expect(siteRoute('#/reset/Ab_-9')).toEqual({ page: 'reset', code: 'Ab_-9' }); expect(siteRoute('#/reset/').page).toBe('missing');
    expect(siteRoute('#/privacy').page).toBe('privacy'); expect(needsAccount(siteRoute('#/products/abc'))).toBe(true); expect(needsAccount(siteRoute('#/demo'))).toBe(false);
  });
});
it('does not end a name in the middle, where the shop cut it', () => {
  expect(tidy('OnePlus Nord Buds 4 Pro E518A Radiant Gray in')).toBe('OnePlus Nord Buds 4 Pro E518A Radiant Gray');
  expect(tidy('Case for the')).toBe('Case');
  expect(tidy('Logitech Pebble 2')).toBe('Logitech Pebble 2');
});
