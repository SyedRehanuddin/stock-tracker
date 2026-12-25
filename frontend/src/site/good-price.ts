import { shopOf, type GoodPrice, type More, type Product } from '../lib/tracker';
import { inr } from './answer';

const share = (part: number, whole: number) => Math.max(1, Math.round(Math.abs(1 - part / whole) * 100)) + '%';
/** Our own saved prices, put into words. The server decides which case it is. */
export function goodPrice({ asin, price, list_price }: Pick<Product, 'asin' | 'price' | 'list_price'>, { kind, days, days_needed, usual, list_price_seen }: GoodPrice) {
  // A gap of a few rupees is not worth a doubt.
  const crossed = list_price !== null && list_price_seen === false && (price === null || list_price >= price * 1.05) ? `${shopOf(asin)} crosses out ${inr(list_price)}. It never cost that much in our ${days} days of checks.` : null;
  if (kind === 'early') return { words: 'Too early to say.', detail: `There ${days === 1 ? 'is 1 day' : `are ${days} days`} of prices so far. From day ${days_needed}, this compares today with the usual price.`, crossed };
  if (kind === 'none' || price === null || usual === null) return { words: 'No price right now.', detail: usual === null ? 'The answer comes once it has been on sale for a while.' : `It usually costs ${inr(usual)}.`, crossed };
  if (kind === 'usual') return { words: 'The usual price.', detail: price === usual ? `It costs ${inr(usual)} most of the time.` : `It usually costs ${inr(usual)}, so today is about the same.`, crossed };
  if (kind === 'high') return { words: 'More than usual.', detail: `It usually costs ${inr(usual)}. Today is ${share(price, usual)} more.`, crossed };
  return { words: kind === 'lowest' ? 'The lowest yet.' : 'Less than usual.', detail: `It usually costs ${inr(usual)}. Today is ${share(price, usual)} less${kind === 'lowest' ? `, and nothing in the last ${days} days was lower` : ''}.`, crossed };
}

/** A price worth waiting for, or null when there is none or it is the target already. */
export function waitFor(target: number | null, { target: fair, target_days, days }: GoodPrice) {
  if (fair === null || target_days === null || target === fair) return null;
  return { price: fair, words: `It cost ${inr(fair)} or less on ${target_days} of ${days} days, so that is worth waiting for.` };
}

/** Amazon counts what buyers write about. Two thirds one way is an opinion, anything between is a disagreement. */
export function sides(topics: More['topics']) {
  const part = ({ liked, disliked }: More['topics'][number]) => liked / (liked + disliked);
  return [
    { title: 'They like', topics: topics.filter(topic => part(topic) >= 2 / 3) },
    { title: 'They disagree on', topics: topics.filter(topic => part(topic) < 2 / 3 && part(topic) > 1 / 3) },
    { title: 'They don’t like', topics: topics.filter(topic => part(topic) <= 1 / 3) },
  ].filter(side => side.topics.length > 0);
}
