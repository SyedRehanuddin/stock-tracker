import { useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from 'react';
import type { Point, Product } from '../lib/tracker';
import { answer, day, inr, moment, ruler } from './answer';

const YOUNG = 3 * 86_400_000;
/** The saved prices as one stepped line in a square of 1000 by 1000, and the amounts at its top and bottom. */
function track(points: Point[], today: number, saved: number | null) {
  const known = points.filter(point => point.price !== null).map(point => point.price!);
  const top = Math.max(today, saved ?? 0, ...known), floor = Math.min(today * 0.8, saved ?? today, ...known), room = (top - floor) * 0.14;
  const begin = points.length ? Date.parse(points[0].checked_at) : Date.now(), span = points.length ? Math.max(1, Date.parse(points.at(-1)!.checked_at) - begin) : 1;
  // Today's label stands above or below its dot, so the dot keeps a third of the height free on both sides.
  const high = Math.max(top + room, today + (today - floor + room) * 0.5), low = Math.min(floor - room, today - (high - today) * ((saved ?? 0) > today ? 0.7 : 0.5));
  let path = '', open = false, end = 1000;
  points.forEach(point => {
    const x = ((Date.parse(point.checked_at) - begin) / span * 1000).toFixed(1);
    if (point.price === null) { if (open) { path += `H${x}`; end = Number(x); } open = false; return; }
    const y = ((high - point.price) / (high - low) * 1000).toFixed(1);
    path += open ? `H${x}V${y}` : `M${x} ${y}`;
    open = true;
  });
  // Hundreds of changes drawn thickly would run together into one dark block.
  return { path, open, end, low, high, begin, span, busy: known.filter((amount, index) => index > 0 && amount !== known[index - 1]).length > 60 };
}
const Line = ({ path, busy }: { path: string; busy: boolean }) => <><path className="stage-area" d={path.lastIndexOf('M') ? '' : `${path}V1000H0Z`} /><path className={'stage-line' + (busy ? ' stage-busy' : '')} d={path} pathLength={1} /></>;
/** The room to the right of the first price, where the next checks will draw the line. No price is made up for it. */
const Next = ({ below }: { below: boolean }) => <><span className="stage-next" aria-hidden /><p className={'stage-start' + (below ? ' stage-low' : '')}><b>The line starts here.</b> <span>The price is read two to four times a day.</span></p></>;
const FirstDates = ({ begin }: { begin: number }) => <><span>First price saved on {day(begin)}.<span className="stage-small"> The line starts with the next one.</span></span><span>Next checks</span></>;

/** The same line on pages where nothing can be changed. */
export function Trace({ points }: { points: Point[] }) {
  const known = points.filter(point => point.price !== null);
  if (!known.length) return null;
  const last = known.at(-1)!.price!, { path, open, end, busy, low, high, begin, span } = track(points, last, null), first = points.length < 2;
  const dates = [day(begin), day(begin + span / 2), day(begin + span)];
  return <div className={'stage' + (first ? ' stage-first stage-still' : '')} style={{ '--today': (high - last) / (high - low) * 100 } as CSSProperties}>
    <div className="stage-box">{!first && <svg viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-hidden><Line path={path} busy={busy} /></svg>}{first && <Next below={false} />}{open ? <span className="stage-dot" aria-hidden /> : <span className="stage-end" style={{ left: end / 10 + '%' }} aria-hidden />}</div>
    <div className="stage-dates">{first ? <FirstDates begin={begin} /> : <><span>{dates[0]}</span>{new Set(dates).size > 2 && <span>{dates[1]}</span>}<span>{open ? 'Today' : 'Sold out'}</span></>}</div>
  </div>;
}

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
  const { path, busy, low, high, begin, span } = useMemo(() => track(points ?? [], price ?? 0, saved), [points, price, saved]);
  // One control, shown once: nothing to grab until it is known whether there is a history to draw.
  if (points === null && price !== null) return <div className="stage-wait" aria-busy="true" aria-label="Loading the price history" />;
  if (!ready) return null;

  const scale = ruler(price, [saved, product.lowest, product.highest]), at = target ?? price * 0.9;
  const share = (amount: number) => Math.max(0, Math.min(1, (high - amount) / (high - low))) * 100;
  const move = (amount: number) => {
    const next = scale.value(scale.index(Math.max(low, Math.min(high, amount))));
    if (next === target) return;
    if (held && at < price && next >= price) navigator.vibrate?.(14); // Android phones answer the finger when the target is reached.
    onTarget(next);
  };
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
  const now = answer(product), same = day(begin) === day(begin + span), first = !enough && points.length > 0;
  // Said plainly while there is little to see, so an empty graph is not taken for a broken one.
  const note = enough && span < YOUNG ? `Watching since ${day(begin)}. The line grows with every check.` : '';
  return <div className={'stage' + (held ? ' stage-held' : '') + (enough ? '' : ' stage-first')} style={spot}>
    <div ref={box} className="stage-box" onPointerMove={look} onPointerLeave={() => setRead(null)}>
      <svg viewBox="0 0 1000 1000" preserveAspectRatio="none" role="img" aria-label={!enough ? `The price of ${product.name ?? 'this product'} is ${inr(price)}. There is no history to show yet.` : `${sample ? 'Sample price history' : 'Price history'} of ${product.name ?? 'this product'}, from ${day(begin)} to ${day(begin + span)}. Lowest ${inr(product.lowest ?? price)}, highest ${inr(product.highest ?? price)}, today ${inr(price)}.`}>
        {enough && <Line path={path} busy={busy} />}
      </svg>
      {first && <Next below={at > price} />}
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
    <div className="stage-dates">{first ? <FirstDates begin={begin} /> : <><span>{note || (points.length ? day(begin) : '')}</span>{!note && !same && ![day(begin), day(begin + span)].includes(day(middle)) && <span>{day(middle)}</span>}<span>Today</span></>}</div>
  </div>;
}
