import type { History, Point, Summary } from './tracking-contracts';
import { amountUnits, sameScope } from './tracking-contracts';
export function mergeHistory(first: History, next: History): History {
  const last = first.items.at(-1);
  if (!sameScope(first.scope, next.scope) || first.snapshot_sequence !== next.snapshot_sequence || JSON.stringify(first.extrema) !== JSON.stringify(next.extrema) || first.next_sequence === null || !last || !next.items.length || next.items[0].sequence <= last.sequence || Date.parse(next.items[0].check_completed_at) < Date.parse(last.check_completed_at) || next.items.some(p => first.items.some(prior => p.observation_id === prior.observation_id)) || first.items.length + next.items.length > 500) throw new Error('Inconsistent history snapshot.');
  const merged = { ...next, items: [...first.items, ...next.items] };
  validateLoadedHistory(merged);
  return merged;
}
export function matchSnapshot(summary: Summary, page: History): void {
  if (!sameScope(summary.scope, page.scope) || summary.snapshot_sequence !== page.snapshot_sequence || JSON.stringify(summary.extrema) !== JSON.stringify(page.extrema)) throw new Error('Inconsistent tracking snapshot.');
  validateLoadedHistory(page);
  if (page.next_sequence === null && (summary.latest?.observation_id ?? null) !== (page.items.at(-1)?.observation_id ?? null)) throw new Error('Inconsistent latest observation.');
}
function validateLoadedHistory(history: History): void {
  if (history.items.length > history.extrema.observation_count) throw new Error('Too many history points.');
  if (history.next_sequence !== null) {
    if (history.items.length >= history.extrema.observation_count) throw new Error('Inconsistent history continuation.');
    return;
  }
  const prices = history.items.flatMap(p => p.price ? [amountUnits(p.price.amount)] : []);
  const low = prices.reduce((a, b) => a < b ? a : b, prices[0]), high = prices.reduce((a, b) => a > b ? a : b, prices[0]);
  if (history.items.length !== history.extrema.observation_count || prices.length !== history.extrema.price_count || prices.length > 0 && (low !== amountUnits(history.extrema.lowest!.amount) || high !== amountUnits(history.extrema.highest!.amount))) throw new Error('Incomplete history snapshot.');
}
export function chartSegments(points: Point[]): Point[][] {
  const segments: Point[][] = [];
  let segment: Point[] = [];
  for (const p of points) {
    if (p.price === null || p.gap_reason !== null || p.availability === 'UNKNOWN') { segment = []; continue; }
    if (!segment.length || segment.at(-1)!.sequence + 1 !== p.sequence) { segment = []; segments.push(segment); }
    segment.push(p);
  }
  return segments;
}
export function formatINR(money: { amount: string } | null): string {
  if (money === null) return 'Not recorded';
  const [whole, fraction = ''] = money.amount.split('.');
  return '₹' + new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 }).format(BigInt(whole)) + '.' + fraction.replace(/0+$/, '').padEnd(2, '0');
}
