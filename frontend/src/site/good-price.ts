import type { GoodPrice, Product } from '../lib/tracker';
import { inr } from './answer';

const share = (part: number, whole: number) => Math.max(1, Math.round(Math.abs(1 - part / whole) * 100)) + '%';
/** Our own saved prices, put into words. The server decides which case it is. */
export function goodPrice({ price, list_price }: Pick<Product, 'price' | 'list_price'>, { kind, days, days_needed, usual, list_price_seen }: GoodPrice) {
  const crossed = list_price !== null && list_price_seen === false ? `Amazon crosses out ${inr(list_price)}. In ${days} days of checks it never cost that much.` : null;
  if (kind === 'early') return { words: 'Too early to say.', detail: `There ${days === 1 ? 'is 1 day' : `are ${days} days`} of prices so far. From day ${days_needed}, this compares today with the usual price.`, crossed };
  if (kind === 'none' || price === null || usual === null) return { words: 'No price right now.', detail: usual === null ? 'The answer comes once it has been on sale for a while.' : `It usually costs ${inr(usual)}.`, crossed };
  if (kind === 'usual') return { words: 'The usual price.', detail: price === usual ? `It costs ${inr(usual)} most of the time.` : `It usually costs ${inr(usual)}, so today is about the same.`, crossed };
  if (kind === 'high') return { words: 'More than usual.', detail: `It usually costs ${inr(usual)}. Today is ${share(price, usual)} more.`, crossed };
  return { words: kind === 'lowest' ? 'The lowest yet.' : 'Less than usual.', detail: `It usually costs ${inr(usual)}. Today is ${share(price, usual)} less${kind === 'lowest' ? `, and nothing in the last ${days} days was lower` : ''}.`, crossed };
}
