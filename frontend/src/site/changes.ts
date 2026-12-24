import type { Update } from '../lib/tracker';
import { day, inr } from './answer';

export function dayName(value: string, now = Date.now()) {
  const at = new Date(value).toDateString();
  return at === new Date(now).toDateString() ? 'Today' : at === new Date(now - 86_400_000).toDateString() ? 'Yesterday' : day(value);
}
/** The first line of a saved alert, as it reads in a sentence. */
const reasons: Record<string, string> = { 'At or below your target price': 'it reached your target', 'Back in stock': 'it is back in stock', 'Price dropped': 'the price dropped', 'New seller': 'it has a new seller', 'Cheaper than you paid': 'it is cheaper than you paid' };
export function sentence({ kind, before, after, seller, seller_before, text, status, by }: Update) {
  if (kind === 'price') return before !== null && after !== null ? `${after < before ? 'Fell' : 'Rose'} from ${inr(before)} to ${inr(after)}` : 'The price changed';
  if (kind === 'sold-out') return 'Sold out';
  if (kind === 'back') return 'Back in stock' + (after === null ? '' : ` at ${inr(after)}`);
  if (kind === 'seller') return `Now sold by ${seller}, before by ${seller_before}`;
  const reason = text === null ? '' : reasons[text] ?? text, what = by.length === 2 ? 'Telegram message and email' : by[0] === 'email' ? 'Email' : by[0] === 'telegram' ? 'Telegram message' : 'Message';
  return `${what} ${status === 'sent' ? 'sent' : status === 'waiting' ? 'waiting to be sent' : 'not sent'}${reason && ': ' + reason}`;
}
