import { describe, expect, it } from 'vitest';
import type { GoodPrice, Update } from '../src/lib/tracker';
import { demoProducts } from '../src/site/demo-data';
import { demoDetails, demoUpdates } from '../src/site/demo-details';
import { goodPrice } from '../src/site/good-price';
import { dayName, joined, sentence } from '../src/site/changes';

const good: GoodPrice = { kind: 'usual', days: 60, days_needed: 14, usual: 1000, lowest: 800, highest: 1200, list_price_seen: false, target: null, target_days: null };
const words = (more: Partial<GoodPrice>, price: number | null = 1000, list_price: number | null = null) => goodPrice({ asin: 'B0GQTSHLLR', price, list_price }, { ...good, ...more });
const change: Update = { kind: 'price', at: '2026-12-23T10:00:00Z', product_id: null, name: null, before: 1000, after: 900, seller_before: null, seller: null, text: null, shop: null, status: null, by: [] };

describe('is this a good price?', () => {
  it('compares today with the usual price', () => {
    expect(words({ kind: 'low' }, 900)).toMatchObject({ words: 'Less than usual.', detail: 'It usually costs ₹1,000. Today is 10% less.' });
    expect(words({ kind: 'lowest' }, 800).detail).toBe('It usually costs ₹1,000. Today is 20% less, and nothing in the last 60 days was lower.');
    expect(words({ kind: 'high' }, 1200)).toMatchObject({ words: 'More than usual.', detail: 'It usually costs ₹1,000. Today is 20% more.' });
    expect(words({ kind: 'none' }, null).detail).toBe('It usually costs ₹1,000.');
  });
  it('says so when there are too few days', () => {
    expect(words({ kind: 'early', days: 1, usual: null })).toMatchObject({ words: 'Too early to say.', detail: 'There is 1 day of prices so far. From day 14, this compares today with the usual price.' });
  });
  it('doubts a crossed-out price only when our own prices do', () => {
    expect(words({}, 1000, 3000).crossed).toBe('Amazon crosses out ₹3,000. It never cost that much in our 60 days of checks.');
    expect(words({ list_price_seen: true }, 1000, 1200).crossed).toBeNull();
    expect(words({ list_price_seen: null }, 1000, 3000).crossed).toBeNull();
    expect(words({}, 1000, 1049).crossed).toBeNull(); // A few rupees are not worth a doubt.
  });
});
describe('what changed', () => {
  it('is one short sentence', () => {
    expect(sentence(change)).toBe('Fell from ₹1,000 to ₹900');
    expect(sentence({ ...change, after: 1100 })).toBe('Rose from ₹1,000 to ₹1,100');
    expect(sentence({ ...change, kind: 'back' })).toBe('Back in stock at ₹900');
    expect(sentence({ ...change, kind: 'seller', seller_before: 'A', seller: 'B' })).toBe('Now sold by B, before by A');
    expect(sentence({ ...change, kind: 'alert', text: 'Back in stock', status: 'not-sent' })).toBe('Message not sent: it is back in stock');
    expect(sentence({ ...change, kind: 'alert', text: 'Back in stock', status: 'sent', by: ['email'] })).toBe('Email sent: it is back in stock');
    expect(sentence({ ...change, kind: 'alert', text: 'Back in stock', status: 'sent', by: ['telegram', 'email'] })).toBe('Telegram message and email sent: it is back in stock');
  });
  it('names the day', () => {
    const now = new Date(2026, 11, 24, 1).getTime();
    expect([dayName(new Date(2026, 11, 24, 0, 30).toISOString(), now), dayName(new Date(2026, 11, 23, 23).toISOString(), now), dayName(new Date(2026, 11, 20).toISOString(), now)]).toEqual(['Today', 'Yesterday', '20 Dec']);
  });
});
describe('the demo', () => {
  it('has details for every product and changes that match its history', () => {
    for (const product of demoProducts) {
      const found = demoDetails(product.id);
      expect(found.photos.length).toBeGreaterThan(2); expect(found.options.length === 0 || found.options.some(option => option.asin === product.asin)).toBe(true);
      expect(Math.abs(found.stars!.reduce((a, b) => a + b) - product.ratings_count!)).toBeLessThanOrEqual(2); // The counts come from rounded shares.
    }
    expect(demoDetails('keyboard').good_price).toMatchObject({ kind: 'low', list_price_seen: false, days: 60 });
    expect(demoUpdates(demoProducts)[0]).toMatchObject({ kind: 'price', before: 2149, after: 1924 });
    expect(demoUpdates([])).toEqual([]);
  });
});
describe('one line for a change and its message', () => {
  const told: Update = { ...change, kind: 'alert', product_id: 'a', before: null, after: null, text: 'Lowest price so far', status: 'waiting', by: ['email'] }, fell: Update = { ...change, product_id: 'a' };
  it('puts them together only for the same product and the same check', () => {
    expect(joined([told, fell])).toEqual([{ ...fell, told }]);
    expect(joined([{ ...told, product_id: 'b' }, fell])).toHaveLength(2);
    expect(joined([{ ...told, at: '2026-12-23T12:00:00Z' }, fell])).toHaveLength(2);
    expect(joined([{ ...told, product_id: null }, { ...fell, product_id: null }])).toHaveLength(2);
  });
  it('says the reason in a sentence', () => { expect(sentence(told)).toBe('Email waiting to be sent: it is the lowest price so far'); });
});
