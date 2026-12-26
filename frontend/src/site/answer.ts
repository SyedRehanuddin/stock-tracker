import { shopOf, type Product } from '../lib/tracker';

export type Tone = 'wait' | 'near' | 'buy' | 'none';
export interface Answer { tone: Tone; words: string; detail: string }
type Priced = Pick<Product, 'price' | 'target' | 'available' | 'checked_at'> & Partial<Pick<Product, 'stopped' | 'failed_checks' | 'wrong_link'>>;

const rupees = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', minimumFractionDigits: 0, maximumFractionDigits: 2 });
/** 4599 is ₹4,599 and 4599.5 is ₹4,599.50. */
export const inr = (value: number) => rupees.format(value).replace(/(\.\d)$/, '$10');
export const plain = (value: number) => value.toLocaleString('en-IN', { maximumFractionDigits: 2 });

const NEAR = 0.05, FAR = 0.3, OLD = 36 * 3_600_000;
/** Checks have stopped and the last one was a while ago, so its price is no reason to buy or to wait. */
export const outdated = ({ stopped, checked_at }: Pick<Priced, 'stopped' | 'checked_at'>) => stopped === true && checked_at !== null && Date.now() - Date.parse(checked_at) > OLD;
/** What the last price is called: today's, unless it is too old for that or nobody can pay it now. */
export const when = (product: Pick<Priced, 'stopped' | 'checked_at' | 'available'>) => outdated(product) ? 'on ' + day(product.checked_at!) : product.available === false ? 'last price' : 'today';
export function answer(product: Priced): Answer {
  const { price, target, available, checked_at } = product;
  if (checked_at !== null && outdated(product)) return price === null || available === false ? { tone: 'none', words: 'Sold out.', detail: `It was sold out on ${day(checked_at)}.` } : { tone: 'none', words: 'Old price.', detail: `This price is from ${day(checked_at)}.` };
  if (checked_at === null && product.wrong_link) return { tone: 'none', words: 'Wrong link.', detail: 'It opens a different product or none at all, so there is no price.' };
  if (checked_at === null && product.stopped) return { tone: 'none', words: 'No price.', detail: 'Its price was never read.' };
  if (checked_at === null && product.failed_checks) return { tone: 'none', words: 'No price.', detail: 'It couldn’t be read yet. The next check tries again.' };
  if (checked_at === null) return { tone: 'none', words: 'Checking.', detail: 'The first price arrives with the next check.' };
  if (available === false || price === null) return { tone: 'none', words: 'Sold out.', detail: 'You get a message when it is back in stock.' };
  if (target === null) return { tone: 'none', words: 'Your call.', detail: 'Set a target and this page answers for you.' };
  const gap = price - target;
  if (gap <= 0) return { tone: 'buy', words: 'Buy it.', detail: gap === 0 ? 'It is exactly at your target.' : `It is ${inr(-gap)} below your target.` };
  const near = gap / price <= NEAR;
  return {
    tone: near ? 'near' : 'wait', words: near ? 'Almost.' : 'Not yet.',
    detail: `It is ${inr(gap)} above your target.`,
  };
}
/** Closest to buying first, then products without a target, then those without a price. */
export const byCloseness = (a: Priced, b: Priced) => rank(a) - rank(b);
const rank = (p: Priced) => p.price === null || p.available === false ? 3 : p.target === null || outdated(p) ? 2 : Math.min(1, (p.price - p.target) / p.price);

/** Amazon names carry the whole specification. Keep the part people say out loud. */
export function shortName(product: Pick<Product, 'name' | 'asin'>): string {
  if (!product.name) return `${shopOf(product.asin)} product ${product.asin}`;
  const first = product.name.split(/\s*[|(,;]|\s[-–—:]\s|\swith\s/i)[0].trim() || product.name;
  const short = first.length <= 56 ? first : first.slice(0, 57).replace(/\s+\S*$/, '');
  // Two colours of one product have the same first words. The colour stands in brackets at the end: "… (Black)".
  const kind = /\(([A-Z][a-z]+(?: [A-Z][a-z]+){0,2})\)$/.exec(product.name.trim())?.[1];
  return tidy(short) + (kind && kind.length <= 20 && !short.includes(kind) ? `, ${kind}` : '');
}
/** The shops cut long names at a fixed length, so some end in the middle: "Radiant Gray in". */
export const tidy = (name: string) => name.replace(/(?:\s+(?:in|for|and|of|the|by|to|from|with|&|-))+$/i, '');

/** The ruler moves in shop prices: 4,049 then 4,099 then 4,149. */
export function ruler(price: number, others: (number | null)[]) {
  const magnitude = 10 ** Math.floor(Math.log10(Math.max(price, 100) / 100));
  const step = [1, 2, 5, 10].map(n => n * magnitude).find(n => n >= price / 100) ?? magnitude * 10;
  const known = [price * 0.72, price * 1.1, ...others.filter(value => value !== null)];
  const low = Math.max(1, Math.floor(Math.min(...known) / step)), high = Math.ceil(Math.max(...known) / step) + 1;
  const value = (index: number) => {
    const shop = Math.max(1, index * step - 1);
    return Math.abs(shop - price) < step / 2 ? price : shop;
  };
  const min = low * step - 1, max = high * step - 1;
  return { low, high, step, value, index: (amount: number) => Math.round((amount + 1) / step), percent: (amount: number) => Math.max(0, Math.min(100, (amount - min) / (max - min) * 100)) };
}
/** Accepts what people type: "4,099", "₹4099", " 4099.50 ". */
export function readAmount(text: string): number | null {
  const clean = text.replace(/[₹,\s]/g, '').replace(/^rs\.?/i, '');
  if (!/^\d{1,8}(?:\.\d{1,2})?$/.test(clean)) return null;
  const amount = Number(clean);
  return amount > 0 ? amount : null;
}
export function ago(value: string, now = Date.now()): string {
  const minutes = Math.max(0, Math.round((now - Date.parse(value)) / 60_000));
  if (minutes < 2) return 'just now';
  if (minutes < 60) return `${minutes} minutes ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return hours === 1 ? '1 hour ago' : `${hours} hours ago`;
  return 'on ' + day(value);
}
export const day = (value: string | number) => new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short' }).format(new Date(value));
export const moment = (value: string | number) => new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }).format(new Date(value));
/** The headline over a list of products. */
export function summary(products: Priced[]): { tone: Tone; words: string } {
  const answers = products.map(answer), buy = answers.filter(a => a.tone === 'buy').length;
  if (buy) return { tone: 'buy', words: buy === 1 ? 'One to buy today.' : `${['', '', 'Two', 'Three', 'Four', 'Five'][buy] ?? buy} to buy today.` };
  if (answers.some(a => a.tone === 'near')) return { tone: 'near', words: 'Nearly there.' };
  if (answers.some(a => a.tone === 'wait')) return { tone: 'wait', words: 'Nothing to buy today.' };
  return { tone: 'none', words: products.some(p => !p.stopped) ? 'Waiting for prices.' : 'Checks have stopped.' };
}

/** The photo rises and grows as the target comes closer to today's price, and stands clearly forward when it is time to buy. */
export function lift(product: Priced) {
  if (answer(product).tone === 'buy') return 'scale(1.08)';
  const { price, target } = product;
  const near = price === null || target === null ? 1 : Math.max(0, Math.min(1, 1 - (1 - target / price) / FAR));
  return near === 1 ? undefined : `translateY(${((1 - near) * 12).toFixed(1)}px) scale(${(0.92 + 0.08 * near).toFixed(3)})`;
}
