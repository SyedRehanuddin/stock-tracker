import { useEffect, useMemo, useState } from 'react';
import type { Point, Product } from '../lib/tracker';
import { day, inr } from './answer';
import { movement } from './list';

const HEIGHT = 64, PAD = 7;
/** The target is left out when it is so far away that the price moves would be squeezed flat. */
const SQUEEZED = 0.1;
/** The height stands for at least this share of the price, so a gap of one rupee does not look like a long way. */
const LEAST = 0.08;
export function sparkLine(points: Point[], target: number | null) {
  const known = points.filter(point => point.price !== null).map(point => point.price!);
  if (!known.length) return null;
  const low = Math.min(...known), high = Math.max(...known), moved = high - low;
  const near = target !== null && (moved === 0 || moved / (Math.max(high, target) - Math.min(low, target)) >= SQUEEZED);
  const above = near ? Math.max(high, target) : high, below = near ? Math.min(low, target) : low;
  const room = Math.max(0, high * LEAST - (above - below)) / 2, top = above + room, floor = below - room;
  const begin = Date.parse(points[0].checked_at), span = Date.parse(points.at(-1)!.checked_at) - begin;
  const x = (point: Point) => span ? (Date.parse(point.checked_at) - begin) / span * 100 : 100;
  const y = (amount: number) => top === floor ? HEIGHT / 2 : PAD + (top - amount) / (top - floor) * (HEIGHT - 2 * PAD);
  // A price stays until the next check says otherwise. While it is sold out there is no line.
  let path = '', open = false, height = 0, end: [number, number] = [0, 0];
  for (const point of points) {
    const at = x(point).toFixed(2);
    if (point.price === null) { if (open) { path += `H${at}`; end = [x(point), height]; } open = false; continue; }
    path += open ? `H${at}V${y(point.price).toFixed(1)}` : `M${at} ${y(point.price).toFixed(1)}`;
    height = y(point.price); open = true;
  }
  return { path, goal: near ? y(target) : null, now: open ? height : null, /** Where the line stopped, when it is sold out now. */ stopped: open ? null : end, busy: known.filter((amount, index) => index > 0 && amount !== known[index - 1]).length > 60 };
}
/** A small price history for lists. The words under it say what it shows, so the drawing itself is hidden from screen readers. */
export function Spark({ product, load, sample = false }: { product: Product; load: (id: string, signal: AbortSignal) => Promise<Point[]>; sample?: boolean }) {
  const { id, target, checked_at } = product, [points, setPoints] = useState<Point[] | null>(null), [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    load(id, controller.signal).then(next => { setPoints(next); setFailed(false); }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [id, load, checked_at]);
  const line = useMemo(() => points && sparkLine(points, target), [points, target]);
  const last = points?.filter(point => point.price !== null).at(-1)?.price ?? undefined;
  if (!points || !line) return <span className="spark spark-empty" data-ready={points !== null || failed}>{points ? 'The graph starts with the first price.' : failed ? 'The graph couldn’t be loaded.' : ''}</span>;
  return <span className="spark" data-ready>
    <span className="spark-box" aria-hidden>
      <svg viewBox={`0 0 100 ${HEIGHT}`} preserveAspectRatio="none">
        {line.goal !== null && <line x1="0" x2="100" y1={line.goal} y2={line.goal} />}
        <path className={line.busy ? 'spark-busy' : undefined} d={line.path} />
      </svg>
      {line.now !== null && <span className="spark-now" style={{ top: line.now }} />}
      {line.stopped && <span className="spark-now spark-stopped" style={{ left: `calc(${line.stopped[0]}% - 5px)`, top: line.stopped[1] }} />}
    </span>
    <span className="spark-words"><span>{sample ? 'Sample prices' : `Since ${day(points[0].checked_at)}`}</span> <span>{product.price === null && last !== undefined ? `Last price ${inr(last)}` : movement(product)}</span></span>
  </span>;
}
