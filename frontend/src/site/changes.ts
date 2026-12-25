import type { Update } from '../lib/tracker';
import { day, inr } from './answer';

export function dayName(value: string, now = Date.now()) {
  const at = new Date(value).toDateString();
  return at === new Date(now).toDateString() ? 'Today' : at === new Date(now - 86_400_000).toDateString() ? 'Yesterday' : day(value);
}
/** The first line of a saved alert, as it reads in a sentence. */
const reasons: Record<string, string> = { 'At or below your target price': 'it reached your target', 'Back in stock': 'it is back in stock', 'Price dropped': 'the price dropped', 'New seller': 'it has a new seller', 'Cheaper than you paid': 'it is cheaper than you paid', 'Lowest price so far': 'it is the lowest price so far', 'Drop of 10% or more': 'it dropped by 10% or more' };
/** A price drop and the message about it come from the same check, so they are one line of news. */
export type News = Update & { told?: Update };
export function joined(rows: Update[]): News[] {
  const news: News[] = rows.map(row => ({ ...row })), gone = new Set<News>();
  for (const row of news) if (row.kind === 'alert' && row.product_id) {
    const change = news.find(other => !other.told && ['price', 'back', 'seller'].includes(other.kind) && other.product_id === row.product_id && Math.abs(Date.parse(other.at) - Date.parse(row.at)) < 3_600_000);
    if (change) { change.told = row; gone.add(row); }
  }
  return news.filter(row => !gone.has(row));
}
export function sentence({ kind, before, after, seller, seller_before, text, status, by, shop }: Update) {
  const at = shop ? ` at ${shop}` : '';
  if (kind === 'price') return before !== null && after !== null ? `${after < before ? 'Fell' : 'Rose'} from ${inr(before)} to ${inr(after)}${at}` : 'The price changed' + at;
  if (kind === 'sold-out') return 'Sold out' + at;
  if (kind === 'back') return 'Back in stock' + at + (after === null ? '' : ` ${at ? 'for' : 'at'} ${inr(after)}`);
  if (kind === 'seller') return `Now sold by ${seller}${at}, before by ${seller_before}`;
  const reason = text === null ? '' : reasons[text] ?? text.replace(/^Lowest price in/, 'it is the lowest price in').replace(/^Price down/, 'the price is down'), what = by.length === 2 ? 'Telegram message and email' : by[0] === 'email' ? 'Email' : by[0] === 'telegram' ? 'Telegram message' : 'Message';
  return `${what} ${status === 'sent' ? 'sent' : status === 'waiting' ? 'waiting to be sent' : 'not sent'}${reason && ': ' + reason + at}`;
}
