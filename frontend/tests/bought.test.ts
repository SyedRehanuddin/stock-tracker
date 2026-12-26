import { describe, expect, it } from 'vitest';
import { createTracker, photoUrl, shopOf, type GoodPrice } from '../src/lib/tracker';
import { headline, now, onTheDay } from '../src/site/bought-words';
import { sides, waitFor } from '../src/site/good-price';
import { doneSharing, receiveShared, takeShared } from '../src/site/share-in';

const id = '11111111-2222-4333-8444-555555555551', flipkart = 'itm0123456789abc';
const row = { id, asin: 'B0GQTSHLLR', url: 'https://evil.example/', name: 'Buds', image_url: null, paid: '4099.00', bought_at: '2026-12-24T10:00:00Z', usual: '4599.00', lowest: '3999.00', highest: '4999.00', days: 30, price: '3899.00', available: true, checked_at: '2026-12-24T12:00:00Z', follow_until: '2027-01-03T10:00:00Z' };
const bought = { paid: 4099, usual: 4599, lowest: 3999, highest: 4999, days: 30 };
const today = Date.parse('2026-12-25T10:00:00Z'), until = '2027-01-03T10:00:00Z';

describe('what was bought', () => {
  it('is read with an address made from the code, never from the answer', async () => {
    const calls: unknown[] = [], tracker = createTracker(async (...call) => { calls.push(call.slice(0, 3)); return call[0] === 'GET' ? [row, { ...row, asin: flipkart }] : row; });
    expect((await tracker.bought()).map(item => item.url)).toEqual(['https://www.amazon.in/dp/B0GQTSHLLR', 'https://www.flipkart.com/product/p/' + flipkart]);
    expect((await createTracker(async () => [{ ...row, asin: flipkart + '-MOBH2Z9ZNJKYDE4D' }]).bought())[0].url).toBe('https://www.flipkart.com/product/p/' + flipkart + '?pid=MOBH2Z9ZNJKYDE4D');
    const cutout = '/api/tracker/cutouts/0123456789abcdef012345.webp';
    expect((await createTracker(async () => [{ ...row, cutout }, { ...row, cutout: 'https://evil.example' + cutout }, row]).bought()).map(item => item.cutout)).toEqual([cutout, null, null]);
    expect(await tracker.buy(id, '4099')).toMatchObject({ paid: 4099, usual: 4599 });
    expect(calls[1]).toEqual(['POST', `/api/tracker/products/${id}/bought`, { paid: '4099' }]);
  });
  it('refuses an answer it does not understand', async () => {
    for (const wrong of [{ ...row, asin: 'x' }, { ...row, paid: null }, { ...row, available: 'yes' }, { ...row, bought_at: null }]) await expect(createTracker(async () => [wrong]).bought()).rejects.toThrow();
  });
  it('is compared with the usual price only when there is one', () => {
    expect(onTheDay(bought)).toBe('₹500 less than its usual price');
    expect(onTheDay({ ...bought, paid: 4699 })).toBe('₹100 more than its usual price');
    expect(onTheDay({ ...bought, usual: null })).toBe('₹900 below the highest price we saw');
    expect(onTheDay({ ...bought, usual: null, lowest: 4099, highest: 4099, days: 5 })).toBe('The price did not move in the 5 days before');
    expect(onTheDay({ ...bought, usual: null, lowest: null, highest: null, days: 0 })).toBe('Bought before we had prices to compare');
  });
  it('adds up only what is known', () => {
    expect(headline([bought, { ...bought, usual: null }])).toBe('You saved ₹500.');
    expect(headline([{ ...bought, paid: 5000 }])).toBe('One thing bought.');
  });
  it('says what it costs now, and promises a message only while it is followed', () => {
    expect(now({ paid: 4099, price: 3899, available: true, follow_until: until }, today)).toBe('It costs ₹3,899 now, ₹200 less than you paid. You get a message if it gets clearly cheaper before 3 January.');
    expect(now({ paid: 4099, price: 3899, available: true, follow_until: null }, today)).toBe('It costs ₹3,899 at our last check, ₹200 less than you paid.');
    expect(now({ paid: 4099, price: 4099, available: true, follow_until: null }, today)).toBe('It cost the same at our last check.');
    expect(now({ paid: 4099, price: null, available: false, follow_until: null }, today)).toBe('');
  });
});
describe('a suggested target', () => {
  const good: GoodPrice = { kind: 'usual', days: 40, days_needed: 14, usual: 1000, lowest: 800, highest: 1200, list_price_seen: null, target: 900, target_days: 6 };
  it('is offered once, and not when it is the target already', () => {
    expect(waitFor(null, good)).toEqual({ price: 900, words: 'It cost ₹900 or less on 6 of 40 days, so that is worth waiting for.' });
    expect(waitFor(900, good)).toBeNull();
    expect(waitFor(null, { ...good, target: null, target_days: null })).toBeNull();
  });
});
describe('what buyers write', () => {
  const topic = (name: string, liked: number, disliked: number) => ({ name, liked, disliked, about: null });
  it('is sorted by what most of them say, without empty groups', () => {
    expect(sides([topic('Sound', 90, 10), topic('Fit', 50, 50), topic('Battery', 10, 90)]).map(side => [side.title, side.topics[0].name])).toEqual([['They like', 'Sound'], ['They disagree on', 'Fit'], ['They don’t like', 'Battery']]);
    expect(sides([topic('Sound', 90, 10)])).toHaveLength(1);
    expect(sides([])).toEqual([]);
  });
});
describe('Flipkart', () => {
  it('is known by its code, and its photos may be shown', () => {
    expect([shopOf(flipkart), shopOf('B0GQTSHLLR')]).toEqual(['Flipkart', 'Amazon']);
    expect(photoUrl('https://rukminim2.flixcart.com/image/832/832/a.jpeg?q=70')).toBe('https://rukminim2.flixcart.com/image/832/832/a.jpeg?q=70');
    expect(photoUrl('https://rukminim2.flixcart.com.evil.example/a.jpeg')).toBeNull();
  });
});
describe('a link shared from another app', () => {
  const open = (search: string, pathname = '/') => { let address = ''; receiveShared({ search, pathname }, next => { address = next; }); return address; };
  it('is found in the words and taken out of the address', () => {
    expect(open('?title=Buds&text=' + encodeURIComponent('Look at this https://www.amazon.in/dp/B0GQTSHLLR?ref=x now'))).toBe('/#/products');
    expect(takeShared()).toBe('https://www.amazon.in/dp/B0GQTSHLLR?ref=x');
    // As the Flipkart app sends it: the name first, then an address whose "pid" says which colour or size.
    const shared = 'https://dl.flipkart.com/dl/samsung-galaxy-m35/p/itm94360d23ec184?pid=MOBH2Z9ZNJKYDE4D&cmpid=product.share.pp&_refId=PP.1.MOBH2Z9ZNJKYDE4D';
    open('?title=&text=' + encodeURIComponent('Samsung Galaxy M35 5G (DayBreak Blue, 256 GB)\n\n' + shared) + '&url=');
    expect(takeShared()).toBe(shared);
    open('?text=' + encodeURIComponent('Kalpveda Juice 300ml https://amzn.in/d/07DtOyFO'));
    expect(takeShared()).toBe('https://amzn.in/d/07DtOyFO');
    doneSharing();
    expect(takeShared()).toBe('');
  });
  it('is ignored without a link, and on other pages', () => {
    expect(open('?text=hello')).toBe('');
    expect(open('?text=https://www.amazon.in/dp/B0GQTSHLLR', '/p/abc')).toBe('');
    expect(takeShared()).toBe('');
  });
});
