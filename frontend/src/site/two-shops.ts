import { shopOf, type AtShop, type Line, type Product } from '../lib/tracker';
import { day, inr } from './answer';

const DAY = 86_400_000;
export const onSale = (shop: AtShop) => shop.price !== null && shop.available !== false;
/** The shop a second link has to come from. */
export const otherShop = (asin: string) => shopOf(asin) === 'Amazon' ? 'Flipkart' : 'Amazon';
/** The shop's own search, for finding the link. */
export const searchAt = (shop: string, name: string) => shop === 'Flipkart' ? 'https://www.flipkart.com/search?q=' + encodeURIComponent(name) : 'https://www.amazon.in/s?k=' + encodeURIComponent(name);

export interface Verdict { words: string; detail: string; /** The shop to buy from. Null when there is no difference, or no way to tell. */ best: string | null; /** The same in one short sentence, for the top of the page. */ short: string }
/** The server decides by the same rules (backend/app/tracker/compare.py): a sold-out shop or an old price never wins. */
export function verdict(shops: AtShop[]): Verdict {
  const names = shops.map(shop => shopOf(shop.asin)), on = shops.filter(onSale), other = (shop: AtShop) => shops.find(one => one !== shop)!;
  if (!on.length) return { words: 'Sold out at both.', detail: 'You get a message when one of them has it again.', best: null, short: '' };
  if (on.length === 1) {
    const name = shopOf(on[0].asin), missing = other(on[0]), there = shopOf(missing.asin);
    return missing.checked_at === null ? { words: `Waiting for ${there}.`, detail: `Its first price arrives with the next check. ${name} asks ${inr(on[0].price!)}.`, best: null, short: '' }
      : { words: `Only at ${name}.`, detail: `It is sold out at ${there}.`, best: on[0].asin, short: `${there} is sold out.` };
  }
  const fresh = on.filter(shop => shop.fresh);
  if (fresh.length === 1) {
    const old = other(fresh[0]), there = shopOf(old.asin);
    return { words: `${inr(fresh[0].price!)} at ${shopOf(fresh[0].asin)}.`, detail: `The ${there} price is from ${day(old.checked_at!)}, which is too old to compare. Look there yourself before you buy.`, best: null, short: '' };
  }
  const [low, high] = [...on].sort((a, b) => a.price! - b.price!), gap = high.price! - low.price!, percent = Math.round(gap / high.price! * 100), old = fresh.length ? '' : ' Both prices are more than a day old.';
  if (!gap) return { words: 'The same price at both.', detail: `Delivery and offers can decide it.${old}`, best: null, short: `The same price at ${names[0]} and ${names[1]}.` };
  const name = shopOf(low.asin), there = shopOf(high.asin);
  return { words: `${inr(gap)} cheaper at ${name}.`, detail: (percent < 2 ? `That is a small difference, so a delivery charge can turn it around.` : `You pay ${percent}% less than at ${there}.`) + old, best: low.asin, short: `${inr(gap)} cheaper at ${name} than at ${there}.` };
}

/** What a shop asked at a moment: its last check before it. Undefined before the first one. */
export function priceAt({ points }: Line, at: number): number | null | undefined {
  let low = 0, high = points.length;
  while (low < high) { const middle = (low + high) >> 1; if (Date.parse(points[middle].checked_at) <= at) low = middle + 1; else high = middle; }
  return low ? points[low - 1].price : undefined;
}
/** Which shop was the cheaper one before today, by time and not by number of checks. Empty until there are three days with both prices. */
export function usually(lines: Line[]): string {
  if (lines.length !== 2) return '';
  const times = [...new Set(lines.flatMap(line => line.points.map(point => Date.parse(point.checked_at))))].sort((a, b) => a - b), time = [0, 0];
  let both = 0;
  for (let index = 1; index < times.length; index++) {
    const [first, second] = lines.map(line => priceAt(line, times[index - 1])), length = times[index] - times[index - 1];
    if (first == null || second == null) continue;
    both += length;
    if (first !== second) time[first < second ? 0 : 1] += length;
  }
  const days = Math.round(both / DAY);
  if (days < 3) return '';
  const lead = time[0] >= time[1] ? 0 : 1, name = shopOf(lines[lead].asin), part = time[lead] / both;
  if (1 - (time[0] + time[1]) / both >= 0.5) return `In ${days} days of checks, they mostly asked the same.`;
  return part >= 0.95 ? `In ${days} days of checks, ${name} was almost always the cheaper one.` : part >= 0.6 ? `In ${days} days of checks, ${name} was usually the cheaper one.` : `In ${days} days of checks, they took turns being the cheaper one.`;
}
/** " at Flipkart", or nothing while there is only one shop. */
export const atShop = ({ asin, shops }: Pick<Product, 'asin' | 'shops'>) => shops.length ? ` at ${shopOf(asin)}` : '';
