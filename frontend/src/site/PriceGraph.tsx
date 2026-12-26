import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { shopOf, type Line, type Point } from '../lib/tracker';
import { day, inr, moment, plain } from './answer';
import { priceAt } from './two-shops';

const DAY = 86_400_000;
const ranges = [{ days: 7, name: '7 days' }, { days: 30, name: '30 days' }, { days: 0, name: 'All' }];
function niceStep(span: number) {
  const magnitude = 10 ** Math.floor(Math.log10(span));
  return [1, 2, 2.5, 5, 10].map(n => n * magnitude).find(n => n >= span) ?? span;
}
/** Labels at the end of the graph keep apart, and stay as close to their lines as that allows. */
export function apart(heights: number[], gap: number): number[] {
  const order = heights.map((_, index) => index).sort((a, b) => heights[a] - heights[b]), placed = [...heights];
  for (let round = 0; round < 30; round++) for (let index = 1; index < order.length; index++) {
    const above = order[index - 1], below = order[index], short = gap - (placed[below] - placed[above]);
    if (short > 0.01) { placed[above] -= short / 2; placed[below] += short / 2; }
  }
  return placed;
}
/** A price stays until the next check says otherwise, so the line moves in steps. With two shops, `points` holds the better price of each moment and `lines` one line for each shop. */
export function PriceGraph({ points, lines: shops = [], target, name, sample = false }: { points: Point[]; lines?: Line[]; target: number | null; name: string; sample?: boolean }) {
  const two = shops.length === 2;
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
  const changes = useMemo(() => {
    const rows = points.map(point => ({ at: point.checked_at, prices: two ? shops.map(shop => priceAt(shop, Date.parse(point.checked_at))) : [point.price] }));
    return rows.filter((row, index) => index === 0 || row.prices.some((price, shop) => price !== rows[index - 1].prices[shop])).reverse();
  }, [points, shops, two]);
  if (points.length > 1 && !points.some(point => point.price !== null)) return <div className="graph-empty"><p>It was sold out at all {points.length} checks so far. The graph starts when there is a price.</p></div>;
  if (points.length < 2) return <div className="graph-empty"><p>{points.length ? 'One check so far.' : 'No checks yet.'} The graph starts with the second one, later today or tomorrow.</p></div>;
  if (!priced.length) return <div className="graph-empty"><p>It was sold out all this time.</p><button className="button button-line" onClick={() => setDays(0)}>Show all checks</button></div>;

  const begin = Date.parse(shown[0].checked_at), span = Math.max(1, last - begin);
  // Each line starts with the price that was in force when the shown time begins, and goes on to its end.
  const drawn = (two ? shops : [{ asin: '', points: shown }]).map(shop => {
    const before = two ? priceAt(shop, begin) : undefined, inside = shop.points.filter(point => Date.parse(point.checked_at) >= begin).map(point => ({ at: Date.parse(point.checked_at), price: point.price }));
    const steps = before !== undefined && inside[0]?.at !== begin ? [{ at: begin, price: before }, ...inside] : inside;
    return { shop: two ? shopOf(shop.asin) : '', steps, final: steps.at(-1)?.price ?? null, known: steps.filter(step => step.price !== null).at(-1)?.price ?? null };
  });
  const amounts = drawn.flatMap(({ steps }) => steps.map(step => step.price)).filter(price => price !== null);
  const longest = Math.max(...amounts.map(price => inr(price).length), target === null ? 0 : inr(target).length);
  const small = width < 620, height = small ? 300 : 420, left = small ? 0 : Math.max(74, longest * 9), right = small ? 0 : two ? Math.max(170, longest * 9 + 92) : Math.max(128, longest * 9 + 68), top = small ? 34 : 22, bottom = height - 34;
  const low = Math.min(...amounts), high = Math.max(...amounts);
  const showTarget = target !== null && target > low - (high - low || high * 0.1) * 2 && target < high + (high - low || high * 0.1) * 2;
  const floor = Math.min(low, showTarget ? target : low), roof = Math.max(high, showTarget ? target : high);
  const step = niceStep((roof - floor || roof * 0.1) / 3), min = Math.floor((floor - step * 0.25) / step) * step, max = Math.ceil((roof + step * 0.1) / step) * step;
  const x = (time: string | number) => left + ((typeof time === 'number' ? time : Date.parse(time)) - begin) / span * (width - left - right - 10) + 2;
  const y = (price: number) => top + (max - price) / (max - min) * (bottom - top);
  const paths = drawn.map(({ steps }) => {
    let line = '', open = false;
    for (const { at, price } of steps) {
      if (price === null) { if (open) line += `H${x(at).toFixed(1)}`; open = false; continue; }
      line += open ? `H${x(at).toFixed(1)}V${y(price).toFixed(1)}` : `M${x(at).toFixed(1)} ${y(price).toFixed(1)}`;
      open = true;
    }
    return open ? `${line}H${x(last).toFixed(1)}` : line;
  });
  // Where both shops ask the same, one line would hide the other. There they take turns.
  const shared = two ? shown.map((point, index) => ({ from: Date.parse(point.checked_at), to: index + 1 < shown.length ? Date.parse(shown[index + 1].checked_at) : last, prices: shops.map(shop => priceAt(shop, Date.parse(point.checked_at))) }))
    .reduce((line, { from, to, prices: [one, other] }, index, all) => {
      if (one == null || other == null || Math.abs(y(one) - y(other)) >= 2 || to <= from) return line;
      const before = all[index - 1]?.prices, goes = before && before[0] === one && before[1] === other;
      return line + (goes ? `H${x(to).toFixed(1)}` : `M${x(from).toFixed(1)} ${y(one).toFixed(1)}H${x(to).toFixed(1)}`);
    }, '') : '';
  const lines = Array.from({ length: Math.round((max - min) / step) + 1 }, (_, index) => min + index * step);
  const dates = small || span < 4 * DAY ? [begin, last] : [0, 1, 2, 3].map(n => begin + span * n / 3);
  const now = priced.at(-1)!, word = shown.at(-1)!.price === null ? 'last' : 'now', current = picked === null ? null : shown[Math.min(picked, shown.length - 1)];
  const lowest = priced.findIndex(point => point.price === low);
  const lowEnd = priced.slice(lowest).findIndex(point => point.price !== low), lowMiddle = (Date.parse(priced[lowest].checked_at) + Date.parse(priced[lowEnd < 0 ? priced.length - 1 : lowest + lowEnd].checked_at)) / 2;
  const labels = [...(two ? drawn.filter(({ known }) => known !== null).map(({ shop, final, known }) => ({ text: final === null ? `${shop}, sold out` : `${inr(final)} ${shop}`, at: y(known!), kind: shop === drawn[1].shop ? ' graph-strong graph-text-other' : ' graph-strong' })) : [{ text: `${inr(now.price)} ${word}`, at: y(now.price), kind: ' graph-strong' }]), ...(showTarget ? [{ text: `${inr(target)} target`, at: y(target), kind: '' }] : [])];
  const places = apart(labels.map(label => label.at + 5), 22), same = two && drawn[0].final !== null && drawn[0].final === drawn[1].final;
  const said = (shop: string, price: number | null | undefined) => price === undefined ? null : price === null ? `${shop} sold out` : `${shop} ${inr(price)}`;
  const reading = current && two ? shops.map(shop => said(shopOf(shop.asin), priceAt(shop, Date.parse(current.checked_at)))).filter(text => text !== null) : [];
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
    <div className="graph-bar"><p className="graph-read" aria-live="polite">{current && two ? <><b>{reading.join(', ')}</b> {moment(current.checked_at)}</> : current ? <><b>{current.price === null ? 'Sold out' : inr(current.price)}</b> {moment(current.checked_at)}</> : two ? drawn.map(({ shop, steps }, index) => { const own = steps.map(step => step.price).filter(price => price !== null); return own.length > 0 && <span className="graph-each" key={shop}>{index > 0 && ' '}{shop} <b>{inr(Math.min(...own))}</b> to <b>{inr(Math.max(...own))}</b></span>; }) : low === high ? <><b>{inr(low)}</b> at every check</> : <><b>{inr(low)}</b> lowest, <b>{inr(high)}</b> highest</>}</p>
      {total > 7 && <div className="choices" role="group" aria-label="Time shown">{ranges.filter(range => !range.days || range.days < total).map(range => <button key={range.name} type="button" aria-pressed={days === range.days} onClick={() => { setDays(range.days); setPicked(null); }}>{range.name}</button>)}</div>}</div>
    <div ref={box} className={'graph-box' + (seen ? ' graph-seen' : '')}>{width > 0 && <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" tabIndex={0} aria-label={`${sample ? 'Sample price history' : 'Price history'} of ${name}. Lowest ${inr(low)}, highest ${inr(high)}, ${two ? drawn.map(({ shop, final }) => final === null ? `${shop} sold out` : `${shop} now ${inr(final)}`).join(', ') : `${word} ${inr(now.price)}`}${target === null ? '' : `, target ${inr(target)}`}. Use the arrow keys to read each check.`} onPointerMove={point} onPointerDown={point} onPointerLeave={() => setPicked(null)} onKeyDown={key} onBlur={() => setPicked(null)}>
      {lines.map(value => <g key={value}><line className="graph-grid" x1={left} x2={width - right} y1={y(value)} y2={y(value)} />{!small && <text className="graph-axis" x={left - 14} y={y(value) + 5} textAnchor="end">{plain(value)}</text>}</g>)}
      {dates.map((time, index) => <text key={index} className="graph-axis" x={x(time)} y={height - 8} textAnchor={index === 0 ? 'start' : index === dates.length - 1 ? 'end' : 'middle'}>{span < DAY ? moment(time) : day(time)}</text>)}
      {showTarget && <line className="graph-target" x1={left} x2={width - right} y1={y(target)} y2={y(target)} />}
      {two && <path key={'second' + days} className="graph-line graph-other" d={paths[1]} pathLength={1} />}
      <path key={days} className="graph-line" d={paths[0]} pathLength={1} />
      {shared && <path key={'shared' + days} className="graph-shared" d={shared} />}
      {/* On a phone the amounts stand inside the graph, so the lines go behind them. */small && lines.map(value => <text key={value} className="graph-axis graph-inside" x={0} y={y(value) - 7}>{plain(value)}</text>)}
      {!small && high !== low && low !== now.price && <text className="graph-note" x={Math.max(left + 60, x(lowMiddle))} y={y(low) + 24} textAnchor="middle">Lowest {inr(low)}</text>}
      {two ? <>{drawn[1].final !== null && <circle className="graph-now graph-now-other" cx={x(last)} cy={y(drawn[1].final)} r={same ? 11 : 6} />}{drawn[0].final !== null && <circle className="graph-now" cx={x(last)} cy={y(drawn[0].final)} r={6} />}</> : <circle className="graph-now" cx={x(now.checked_at)} cy={y(now.price)} r={6} />}
      {!small && labels.map(({ text, kind }, index) => <text key={text} className={'graph-note' + kind} x={width - right + 12} y={places[index]}>{text}</text>)}
      {current && <g aria-hidden><line className="graph-cross" x1={x(current.checked_at)} x2={x(current.checked_at)} y1={top - 10} y2={bottom} />{!two && current.price !== null && <circle className="graph-now" cx={x(current.checked_at)} cy={y(current.price)} r={6} />}</g>}
    </svg>}</div>
    {two && <ul className="graph-shops">{drawn.map(({ shop, final }) => <li key={shop}><span aria-hidden /> {shop}{small && `, ${final === null ? 'sold out' : inr(final) + ' now'}`}</li>)}</ul>}
    {small && showTarget && <p className="graph-key"><span aria-hidden /> Your target, {inr(target)}</p>}
    {changes.length > 1 && <details className="graph-table"><summary>Every price change</summary><table><thead><tr><th scope="col">From</th>{two ? drawn.map(({ shop }) => <th key={shop} scope="col">{shop}</th>) : <th scope="col">Price</th>}</tr></thead><tbody>{changes.map(({ at, prices }) => <tr key={at}><td>{moment(at)}</td>{prices.map((price, index) => <td key={index}>{price === undefined ? 'Not checked yet' : price === null ? 'Sold out' : inr(price)}</td>)}</tr>)}</tbody></table></details>}
  </div>;
}
