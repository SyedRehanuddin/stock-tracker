import type { Purchase } from '../lib/tracker';
import { inr } from './answer';

const day = (at: string) => new Date(at).toLocaleDateString('en-IN', { day: 'numeric', month: 'long', timeZone: 'Asia/Kolkata' });
type Priced = Pick<Purchase, 'paid' | 'usual' | 'highest' | 'lowest' | 'days'>;
/** How good the price was on the day, from our own saved prices only. */
export function onTheDay({ paid, usual, highest, lowest, days }: Priced): string {
  if (usual !== null) return paid < usual ? `${inr(usual - paid)} less than its usual price` : paid > usual ? `${inr(paid - usual)} more than its usual price` : 'Its usual price';
  if (highest !== null && lowest !== null && highest > lowest && paid < highest) return `${inr(highest - paid)} below the highest price we saw`;
  return days > 1 ? `The price did not move in the ${days} days before` : 'Bought before we had prices to compare';
}
/** What it costs today, and whether that matters. */
export function now({ paid, price, available, follow_until }: Pick<Purchase, 'paid' | 'price' | 'available' | 'follow_until'>, today = Date.now()): string {
  const following = follow_until !== null && Date.parse(follow_until) > today;
  const cost = price === null || available === false ? 'It is sold out now.' : price < paid ? `It costs ${inr(price)} now, ${inr(paid - price)} less than you paid.` : price > paid ? `It costs ${inr(price)} now, ${inr(price - paid)} more than you paid.` : 'It still costs the same.';
  return following ? `${cost} You get a message if it gets clearly cheaper before ${day(follow_until)}.` : price === null || available === false ? '' : cost.replace(' now,', ' at our last check,').replace('It still costs', 'It cost').replace('the same.', 'the same at our last check.');
}
export const boughtOn = (at: string) => `Bought on ${day(at)}`;
/** Only purchases with a usual price count, so the sum is never a guess. */
export function headline(list: Priced[]): string {
  const saved = list.reduce((sum, { paid, usual }) => sum + (usual === null ? 0 : usual - paid), 0);
  return saved > 0 ? `You saved ${inr(saved)}.` : list.length === 1 ? 'One thing bought.' : `${list.length} things bought.`;
}
