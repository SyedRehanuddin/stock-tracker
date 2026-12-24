import { useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from 'react';
import type { Point, Product } from '../lib/tracker';
import { answer, day, inr, moment, ruler } from './answer';

const YOUNG = 3 * 86_400_000;
/**
 * The price history with the target lying across it. Moving the target up to the price is what buying means,
 * so the graph itself is the control. Works with mouse, touch and keyboard.
 */
export function Stage({ product, saved, points, onTarget, sample = false }: { product: Product; saved: number | null; points: Point[] | null; onTarget: (value: number) => void; sample?: boolean }) {
  const box = useRef<HTMLDivElement>(null), grab = useRef(0), [size, setSize] = useState({ width: 0, height: 0 }), [read, setRead] = useState<Point | null>(null), [held, setHeld] = useState(false);
  const { price, target } = product, ready = price !== null && points !== null, enough = ready && points.filter(point => point.price !== null).length > 1;
  useEffect(() => {
    const observer = new ResizeObserver(entries => { const { width, height } = entries[0].contentRect; setSize({ width, height }); });
    if (box.current) observer.observe(box.current);
    return () => observer.disconnect();
  }, [ready]);
  const { path, busy, low, high, begin, span } = useMemo(() => {
    const known = (points ?? []).filter(point => point.price !== null).map(point => point.price!), today = price ?? 0;
    const top = Math.max(today, saved ?? 0, ...known), floor = Math.min(today * 0.8, saved ?? today, ...known), room = (top - floor) * 0.14;
    const start = points?.length ? Date.parse(points[0].checked_at) : Date.now(), length = points?.length ? Math.max(1, Date.parse(points.at(-1)!.checked_at) - start) : 1;
    // Today's label stands above or below its dot, so the dot keeps a third of the height free on both sides.
    const highest = Math.max(top + room, today + (today - floor + room) * 0.5), lowest = Math.min(floor - room, today - (highest - today) * ((saved ?? 0) > today ? 0.7 : 0.5));
    let line = '', open = false;
    points?.forEach(point => {
      const x = ((Date.parse(point.checked_at) - start) / length * 1000).toFixed(1);
      if (point.price === null) { if (open) line += `H${x}`; open = false; return; }
      const y = ((highest - point.price) / (highest - lowest) * 1000).toFixed(1);
      line += open ? `H${x}V${y}` : `M${x} ${y}`;
      open = true;
    });
    // Hundreds of changes drawn thickly would run together into one dark block.
    return { path: line, busy: known.filter((amount, index) => index > 0 && amount !== known[index - 1]).length > 60, low: lowest, high: highest, begin: start, span: length };
  }, [points, price, saved]);
  // One control, shown once: nothing to grab until it is known whether there is a history to draw.
  if (points === null && price !== null) return <div className="stage-wait" aria-busy="true" aria-label="Loading the price history" />;
  if (!ready) return null;

  const scale = ruler(price, [saved, product.lowest, product.highest]), at = target ?? price * 0.9;
  const share = (amount: number) => Math.max(0, Math.min(1, (high - amount) / (high - low))) * 100;
  const move = (amount: number) => { const next = scale.value(scale.index(Math.max(low, Math.min(high, amount)))); if (next !== target) onTarget(next); };
  function down(event: PointerEvent<HTMLElement>) {
    if (event.button) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    grab.current = event.clientY - box.current!.getBoundingClientRect().top - share(at) / 100 * size.height;
    setHeld(true); setRead(null);
  }
  function drag(event: PointerEvent<HTMLElement>) {
    if (!held) return;
    const y = event.clientY - box.current!.getBoundingClientRect().top - grab.current;
    move(high - y / size.height * (high - low));
  }
  function key(event: KeyboardEvent) {
    const steps = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1, PageUp: 5, PageDown: -5 }[event.key];
    if (steps) move(scale.value(scale.index(at) + steps)); else if (event.key === 'Home') move(low); else if (event.key === 'End') move(high); else return;
    event.preventDefault();
  }
  function look(event: PointerEvent) {
    if (held || !enough || event.pointerType !== 'mouse') return;
    const frame = box.current!.getBoundingClientRect(), time = begin + (event.clientX - frame.left) / frame.width * span;
    let index = points!.findIndex(point => Date.parse(point.checked_at) > time) - 1;
    if (index < -1) index = points!.length - 1;
    setRead(points![Math.max(0, index)]);
  }
  const middle = begin + span / 2, spot = { '--today': share(price), '--goal': share(at) } as CSSProperties;
  const now = answer(product), same = day(begin) === day(begin + span);
  // Said plainly while there is little to see, so an empty graph is not taken for a broken one.
  const note = !points.length ? '' : !enough ? `First price saved on ${day(begin)}. The line starts with the next one.` : span < YOUNG ? `Watching since ${day(begin)}. The line grows with every check.` : '';
  return <div className={'stage' + (held ? ' stage-held' : '')} style={spot}>
    <div ref={box} className="stage-box" onPointerMove={look} onPointerLeave={() => setRead(null)}>
      <svg viewBox="0 0 1000 1000" preserveAspectRatio="none" role="img" aria-label={!enough ? `The price of ${product.name ?? 'this product'} is ${inr(price)}. There is no history to show yet.` : `${sample ? 'Sample price history' : 'Price history'} of ${product.name ?? 'this product'}, from ${day(begin)} to ${day(begin + span)}. Lowest ${inr(product.lowest ?? price)}, highest ${inr(product.highest ?? price)}, today ${inr(price)}.`}>
        {enough && <><path className="stage-area" d={path.lastIndexOf('M') ? '' : `${path}V1000H0Z`} /><path className={'stage-line' + (busy ? ' stage-busy' : '')} d={path} pathLength={1} /></>}
      </svg>
      <span className="stage-gap" aria-hidden />
      <span className="stage-dot" aria-hidden />
      <p className={'stage-today' + (at > price ? ' stage-under' : '')}><b>{inr(price)}</b> today</p>
      <div className="stage-goal" onPointerDown={event => { if (event.pointerType === 'mouse') down(event); }} onPointerMove={drag} onPointerUp={() => setHeld(false)} onPointerCancel={() => setHeld(false)}>
        <div className="stage-handle" data-origin role="slider" tabIndex={0} aria-orientation="vertical" aria-label="Your target price" aria-valuemin={Math.max(1, Math.round(low))} aria-valuemax={Math.round(high)} aria-valuenow={at} aria-valuetext={target === null ? 'No target yet' : `${inr(target)}. ${now.words}`} onPointerDown={event => { event.stopPropagation(); down(event); }} onKeyDown={key}>
          <svg viewBox="0 0 14 24" width="14" height="24" aria-hidden><path d="M2 9l5-6 5 6M2 15l5 6 5-6" fill="none" stroke="currentColor" strokeWidth="2.6" /></svg>
          {target === null ? <b>Set a target</b> : <><b>{inr(target)}</b> <span>your target</span></>}
        </div>
      </div>
      {read && <p className="stage-read" style={{ left: `${(Date.parse(read.checked_at) - begin) / span * 100}%` }} aria-hidden><span style={{ transform: `translateX(${-(Date.parse(read.checked_at) - begin) / span * 100}%)` }}>{read.price === null ? 'Sold out' : inr(read.price)}<small>{moment(read.checked_at)}</small></span></p>}
    </div>
    <div className="stage-dates"><span>{note || day(begin)}</span>{!note && !same && ![day(begin), day(begin + span)].includes(day(middle)) && <span>{day(middle)}</span>}<span>Today</span></div>
  </div>;
}
/** A small history for lists. */
export function Spark({ id, target, load }: { id: string; target: number | null; load: (id: string, signal: AbortSignal) => Promise<Point[]> }) {
  const [points, setPoints] = useState<Point[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    load(id, controller.signal).then(setPoints).catch(() => { /* The list works without the small graph. */ });
    return () => controller.abort();
  }, [id, load]);
  const known = points.filter(point => point.price !== null) as (Point & { price: number })[];
  if (known.length < 2) return <span className="spark" />;
  const values = known.map(point => point.price), top = Math.max(...values, target ?? 0), floor = Math.min(...values, target ?? Infinity), range = top - floor || 1;
  const begin = Date.parse(known[0].checked_at), span = Date.parse(known.at(-1)!.checked_at) - begin || 1;
  const x = (point: Point) => ((Date.parse(point.checked_at) - begin) / span * 200).toFixed(1), y = (amount: number) => (4 + (top - amount) / range * 48).toFixed(1);
  return <svg className="spark" viewBox="0 0 200 56" preserveAspectRatio="none" aria-hidden>
    {target !== null && <line x1="0" x2="200" y1={y(target)} y2={y(target)} strokeDasharray="5 5" strokeWidth="1.5" />}
    <path d={known.map((point, index) => index ? `H${x(point)}V${y(point.price)}` : `M${x(point)} ${y(point.price)}`).join('')} fill="none" strokeWidth="2.5" />
  </svg>;
}
