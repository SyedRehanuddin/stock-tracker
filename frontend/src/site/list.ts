import type { Product } from '../lib/tracker';
import { answer, byCloseness, inr } from './answer';

type Listed = Pick<Product, 'price' | 'target' | 'available' | 'checked_at' | 'highest'> & Partial<Pick<Product, 'stopped'>>;
const buyable = (p: Listed) => p.price !== null && p.available !== false;
/** How far the price is under the highest one saved, from 0 to 1. */
export const drop = (p: Listed) => buyable(p) && p.highest ? Math.max(0, 1 - p.price! / p.highest) : 0;

export const orders = [
  { id: 'closest', name: 'Closest to target' }, { id: 'cheapest', name: 'Lowest price' }, { id: 'drop', name: 'Biggest drop' }, { id: 'newest', name: 'Newest' },
] as const;
export type Order = typeof orders[number]['id'];
/** The server lists products in the order they were added. Those without a price always come after the others. */
export function sorted<T extends Listed>(products: T[], order: Order): T[] {
  if (order === 'newest') return [...products].reverse();
  if (order === 'closest') return [...products].sort(byCloseness);
  return [...products].sort((a, b) => Number(buyable(b)) - Number(buyable(a)) || (buyable(a) ? order === 'cheapest' ? a.price! - b.price! : drop(b) - drop(a) : 0));
}
const KEY = 'stocktracker.order';
export function savedOrder(): Order {
  try { return orders.find(order => order.id === localStorage.getItem(KEY))?.id ?? 'closest'; } catch { return 'closest'; }
}
export function saveOrder(order: Order) {
  try { localStorage.setItem(KEY, order); } catch { /* The order still works until the page is closed. */ }
}

/** How far the price is from the target, in rupees and as the drop it needs. */
export function distance(product: Listed): string {
  const { tone, detail } = answer(product);
  if (tone !== 'wait' && tone !== 'near') return detail;
  const gap = product.price! - product.target!, percent = Math.round(gap / product.price! * 100);
  return `${inr(gap)} above your target. It has to drop ${percent < 1 ? 'less than 1' : Math.min(99, percent)}%.`;
}
/** What the small graph shows, in a few words. */
export function movement(product: Listed & Pick<Product, 'lowest'>): string {
  const { price, lowest, highest } = product;
  if (product.checked_at === null) return 'Not checked yet';
  if (!buyable(product)) return 'Sold out now';
  if (lowest === null || highest === null || lowest === highest) return 'No change yet';
  if (price! >= highest) return 'At its highest';
  const percent = Math.round(drop(product) * 100);
  return percent < 1 ? 'Just below its highest' : `${percent}% below its highest`;
}
