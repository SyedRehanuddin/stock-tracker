import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import type { Point } from '../lib/tracker';
import { day, inr, moment, plain } from './answer';

const DAY = 86_400_000;
const ranges = [{ days: 7, name: '7 days' }, { days: 30, name: '30 days' }, { days: 0, name: 'All' }];
function niceStep(span: number) {
  const magnitude = 10 ** Math.floor(Math.log10(span));
  return [1, 2, 2.5, 5, 10].map(n => n * magnitude).find(n => n >= span) ?? span;
}
/** A price stays until the next check says otherwise, so the line moves in steps. */
export function PriceGraph({ points, target, name, sample = false }: { points: Point[]; target: number | null; name: string; sample?: boolean }) {
  const box = useRef<HTMLDivElement>(null), [width, setWidth] = useState(0), [days, setDays] = useState(0), [picked, setPicked] = useState<number | null>(null), [seen, setSeen] = useState(false);
  useEffect(() => {
    const observer = new ResizeObserver(entries => setWidth(Math.round(entries[0].contentRect.width)));
    // The line draws itself the first time it is scrolled into view.
    const view = new IntersectionObserver(entries => { if (entries.some(entry => entry.isIntersecting)) { setSeen(true); view.disconnect(); } }, { threshold: 0.35 });
    if (box.current) { observer.observe(box.current); view.observe(box.current); }
    return () => { observer.disconnect(); view.disconnect(); };
  }, [points.length]);
  const last = points.length ? Date.parse(points.at(-1)!.checked_at) : 0, first = points.length ? Date.parse(points[0].checked_at) : 0;
  const shown = useMemo(() => days ? points.filter(point => Date.parse(point.checked_at) >= last - days * DAY) : points, [points, days, last]);
  const priced = shown.filter(point => point.price !== null) as (Point & { price: number })[];
  const changes = useMemo(() => points.filter((point, index) => index === 0 || point.price !== points[index - 1].price).reverse(), [points]);
  if (points.length > 1 && !points.some(point => point.price !== null)) return <div className="graph-empty"><p>It was sold out at all {points.length} checks so far. The graph starts when there is a price.</p></div>;
  if (points.length < 2) return <div className="graph-empty"><p>{points.length ? 'One check so far.' : 'No checks yet.'} The graph starts with the second one, later today or tomorrow.</p></div>;
  if (!priced.length) return <div className="graph-empty"><p>It was sold out all this time.</p><button className="button button-line" onClick={() => setDays(0)}>Show all checks</button></div>;

  const longest = Math.max(...priced.map(point => inr(point.price).length), target === null ? 0 : inr(target).length);
  const small = width < 620, height = small ? 300 : 420, left = small ? 0 : Math.max(74, longest * 9), right = small ? 0 : Math.max(128, longest * 9 + 68), top = small ? 34 : 22, bottom = height - 34;
  const low = Math.min(...priced.map(point => point.price)), high = Math.max(...priced.map(point => point.price));
  const showTarget = target !== null && target > low - (high - low || high * 0.1) * 2 && target < high + (high - low || high * 0.1) * 2;
  const floor = Math.min(low, showTarget ? target : low), roof = Math.max(high, showTarget ? target : high);
  const step = niceStep((roof - floor || roof * 0.1) / 3), min = Math.floor((floor - step * 0.25) / step) * step, max = Math.ceil((roof + step * 0.1) / step) * step;
  const begin = Date.parse(shown[0].checked_at), span = Math.max(1, last - begin);
  const x = (time: string | number) => left + ((typeof time === 'number' ? time : Date.parse(time)) - begin) / span * (width - left - right - 10) + 2;
  const y = (price: number) => top + (max - price) / (max - min) * (bottom - top);
  let line = '', open = false;
  shown.forEach(point => {
    if (point.price === null) { if (open) line += `H${x(point.checked_at).toFixed(1)}`; open = false; return; }
    line += open ? `H${x(point.checked_at).toFixed(1)}V${y(point.price).toFixed(1)}` : `M${x(point.checked_at).toFixed(1)} ${y(point.price).toFixed(1)}`;
    open = true;
  });
  const lines = Array.from({ length: Math.round((max - min) / step) + 1 }, (_, index) => min + index * step);
  const dates = small || span < 4 * DAY ? [begin, last] : [0, 1, 2, 3].map(n => begin + span * n / 3);
  const now = priced.at(-1)!, word = shown.at(-1)!.price === null ? 'last' : 'now', current = picked === null ? null : shown[Math.min(picked, shown.length - 1)];
  const lowest = priced.findIndex(point => point.price === low);
  const lowEnd = priced.slice(lowest).findIndex(point => point.price !== low), lowMiddle = (Date.parse(priced[lowest].checked_at) + Date.parse(priced[lowEnd < 0 ? priced.length - 1 : lowest + lowEnd].checked_at)) / 2;
  const nowY = y(now.price) + 5, targetY = showTarget ? y(target) + 5 : 0, crowded = showTarget && Math.abs(nowY - targetY) < 22;
  function point(event: PointerEvent<SVGSVGElement>) {
    const at = begin + (event.clientX - event.currentTarget.getBoundingClientRect().left - left) / (width - left - right - 10) * span;
    // The step that is in force at this moment, not the nearest dot.
    let index = shown.findIndex(entry => Date.parse(entry.checked_at) > at) - 1;
    if (index < -1) index = shown.length - 1;
    setPicked(Math.max(0, index));
  }
  function key(event: KeyboardEvent) {
    const move = { ArrowLeft: -1, ArrowRight: 1, Home: -Infinity, End: Infinity }[event.key];
    if (move === undefined) { if (event.key === 'Escape') setPicked(null); return; }
    event.preventDefault();
    setPicked(old => Math.max(0, Math.min(shown.length - 1, (old ?? shown.length - 1) + move)));
  }
  const total = (last - first) / DAY;
  return <div className="graph">
    <div className="graph-bar"><p className="graph-read" aria-live="polite">{current ? <><b>{current.price === null ? 'Sold out' : inr(current.price)}</b> {moment(current.checked_at)}</> : <><b>{inr(low)}</b> lowest, <b>{inr(high)}</b> highest</>}</p>
      {total > 7 && <div className="choices" role="group" aria-label="Time shown">{ranges.filter(range => !range.days || range.days < total).map(range => <button key={range.name} type="button" aria-pressed={days === range.days} onClick={() => { setDays(range.days); setPicked(null); }}>{range.name}</button>)}</div>}</div>
    <div ref={box} className={'graph-box' + (seen ? ' graph-seen' : '')}>{width > 0 && <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" tabIndex={0} aria-label={`${sample ? 'Sample price history' : 'Price history'} of ${name}. Lowest ${inr(low)}, highest ${inr(high)}, ${word} ${inr(now.price)}${target === null ? '' : `, target ${inr(target)}`}. Use the arrow keys to read each check.`} onPointerMove={point} onPointerDown={point} onPointerLeave={() => setPicked(null)} onKeyDown={key} onBlur={() => setPicked(null)}>
      {lines.map(value => <g key={value}><line className="graph-grid" x1={left} x2={width - right} y1={y(value)} y2={y(value)} /><text className="graph-axis" x={small ? 0 : left - 14} y={y(value) + (small ? -7 : 5)} textAnchor={small ? 'start' : 'end'}>{plain(value)}</text></g>)}
      {dates.map((time, index) => <text key={index} className="graph-axis" x={x(time)} y={height - 8} textAnchor={index === 0 ? 'start' : index === dates.length - 1 ? 'end' : 'middle'}>{span < DAY ? moment(time) : day(time)}</text>)}
      {showTarget && <line className="graph-target" x1={left} x2={width - right} y1={y(target)} y2={y(target)} />}
      <path key={days} className="graph-line" d={line} pathLength={1} />
      {!small && high !== low && low !== now.price && <text className="graph-note" x={Math.max(left + 60, x(lowMiddle))} y={y(low) + 24} textAnchor="middle">Lowest {inr(low)}</text>}
      <circle className="graph-now" cx={x(now.checked_at)} cy={y(now.price)} r={6} />
      {!small && <><text className="graph-note graph-strong" x={width - right + 12} y={crowded && nowY <= targetY ? nowY - 10 : crowded ? nowY + 10 : nowY}>{inr(now.price)} {word}</text>{showTarget && <text className="graph-note" x={width - right + 12} y={crowded && nowY <= targetY ? targetY + 10 : crowded ? targetY - 10 : targetY}>{inr(target)} target</text>}</>}
      {current && <g aria-hidden><line className="graph-cross" x1={x(current.checked_at)} x2={x(current.checked_at)} y1={top - 10} y2={bottom} />{current.price !== null && <circle className="graph-now" cx={x(current.checked_at)} cy={y(current.price)} r={6} />}</g>}
    </svg>}</div>
    {small && showTarget && <p className="graph-key"><span aria-hidden /> Your target, {inr(target)}</p>}
    <details className="graph-table"><summary>Every price change</summary><table><thead><tr><th scope="col">From</th><th scope="col">Price</th></tr></thead><tbody>{changes.map(change => <tr key={change.checked_at}><td>{moment(change.checked_at)}</td><td>{change.price === null ? 'Sold out' : inr(change.price)}</td></tr>)}</tbody></table></details>
  </div>;
}
