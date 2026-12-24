import { useEffect, useId, useRef, useState, type PointerEvent } from 'react';
import { amountUnits, type Point } from '../lib/tracking-contracts';
import { chartSegments, formatINR } from '../lib/tracking';
import { fullTime, statusLabel } from '../lib/model';

export function TrackingHistory({ points, complete, descriptionText }: { points: Point[]; complete: boolean; descriptionText?:string }) {
  const title = useId(), description = useId();
  const frame = useRef<HTMLElement | null>(null), [width, setWidth] = useState(720);
  const [inspected, setInspected] = useState<string | null>(null);
  useEffect(() => { const element = frame.current; if (!element) return; const resize = new ResizeObserver(() => setWidth(Math.max(240, Math.floor(element.clientWidth - 48)))); resize.observe(element); return () => resize.disconnect(); }, []);
  const prices = points.flatMap(p => p.price ? [p.price] : []);
  const low = prices.reduce((a, b) => amountUnits(a.amount) < amountUnits(b.amount) ? a : b, prices[0]);
  const high = prices.reduce((a, b) => amountUnits(a.amount) > amountUnits(b.amount) ? a : b, prices[0]);
  const min = low ? amountUnits(low.amount) : 0n, max = high ? amountUnits(high.amount) : 0n;
  const span = max - min, spread = span > 0n ? span : max / 50n > 1000000n ? max / 50n : 1000000n;
  const first = points[0], last = points.at(-1);
  const start = first ? Date.parse(first.check_completed_at) : 0, end = last ? Date.parse(last.check_completed_at) : 0;
  const x = (p: Point) => end === start ? (86 + width - 20) / 2 : 86 + (Date.parse(p.check_completed_at) - start) / (end - start) * (width - 106);
  const y = (p: Point) => span === 0n ? 105 : 174 - (Number(amountUnits(p.price!.amount) - min) / Number(spread) + 0.1) / 1.2 * 138;
  const segments = chartSegments(points);
  const selectedIndex = Math.max(0, inspected === null ? points.length - 1 : points.findIndex(p => p.observation_id === inspected));
  const selected = points[selectedIndex];
  function inspect(event: PointerEvent<SVGSVGElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    const position = (event.clientX-box.left)/box.width*width;
    const closest = points.reduce((best, p) => Math.abs(x(p)-position) < Math.abs(x(best)-position) ? p : best, points[0]);
    if (closest) setInspected(closest.observation_id);
  }
  return <section ref={frame} className="panel tracking-history" aria-labelledby={title}>
    <div className="personal-section-heading"><div><h2 id={title}>Recorded price history</h2><p id={description}>{descriptionText??(complete ? 'Saved observations in this snapshot.' : 'Partial page view · load more to see the remaining points.')} Gaps are never joined.</p></div><span className="neutral-chip">INR</span></div>
    {points.length === 0 ? <div className="tracking-empty"><h3>No saved observations</h3><p>No historical prices are assumed.</p></div> : <>
      <svg className="tracking-chart" viewBox={`0 0 ${width} 230`} role="img" aria-labelledby={title + ' ' + description} onPointerMove={inspect} onPointerDown={inspect}>
        {(span === 0n ? [105] : [47.5, 105, 162.5]).map(row => <line key={row} x1="86" x2={width - 20} y1={row} y2={row} className="tracking-grid" />)}
        {prices.length > 0 && (span === 0n ? <text x="76" y="109" textAnchor="end">{formatINR(low)}</text> : <><text x="76" y="51.5" textAnchor="end">{formatINR(high)}</text><text x="76" y="166.5" textAnchor="end">{formatINR(low)}</text></>)}
        {points.filter(p => p.price === null).map(p => <g key={p.observation_id} className="tracking-gap"><line x1={x(p)} x2={x(p)} y1="36" y2="182" /><circle cx={x(p)} cy="190" r="3" /><title>{`Check ${p.sequence}: ${p.gap_reason ?? 'No comparable price'}`}</title></g>)}
        {segments.map(segment => <polyline data-testid="price-segment" key={segment[0].observation_id} points={segment.map(p => `${x(p)},${y(p)}`).join(' ')} className="tracking-price-line" />)}
        {segments.flatMap(segment => points.length > 20 && segment.length > 2 ? [segment[0], segment.at(-1)!] : segment).map(p => <circle key={p.observation_id} cx={x(p)} cy={y(p)} r="3.5" className="tracking-price-dot"><title>{`${fullTime(p.check_completed_at)} · ${formatINR(p.price)} · Check ${p.sequence}`}</title></circle>)}
        {selected && <g className="tracking-inspection"><line x1={x(selected)} x2={x(selected)} y1="30" y2="186" />{selected.price && <circle cx={x(selected)} cy={y(selected)} r="5" />}</g>}
        {first && <text x="86" y="218">{fullTime(first.check_completed_at)}</text>}
        {last && points.length > 1 && <text className="tracking-last-axis-label" x={width - 20} y="218" textAnchor="end">{fullTime(last.check_completed_at)}</text>}
      </svg>
      {selected && <div className="tracking-inspector">
        <output data-testid="inspected-observation" aria-live="polite"><span>Check #{selected.sequence} · <time dateTime={selected.check_completed_at}>{fullTime(selected.check_completed_at)}</time></span><strong>{formatINR(selected.price)}</strong><span>{statusLabel[selected.availability]}{selected.gap_reason ? ' · '+selected.gap_reason.replaceAll('_',' ').toLowerCase() : ' · Saved price'}</span></output>
        <label>Inspect saved observation<input type="range" min={0} max={Math.max(0,points.length-1)} value={selectedIndex} disabled={points.length<2} aria-valuetext={`Check ${selected.sequence}, ${statusLabel[selected.availability]}, ${formatINR(selected.price)}`} onChange={e=>setInspected(points[Number(e.target.value)].observation_id)} /></label>
      </div>}
      {prices.length === 0 && <p className="tracking-no-prices">These observations contain no comparable saved prices.</p>}
      <details className="tracking-point-details"><summary>Observation details · {points.length} loaded</summary><ol className="tracking-points">{points.map(p => <li key={p.observation_id}><div><strong>Check #{p.sequence}</strong><time dateTime={p.check_completed_at}>{fullTime(p.check_completed_at)}</time></div><div><span>{statusLabel[p.availability]}</span><strong>{formatINR(p.price)}</strong><small>{p.gap_reason ? p.gap_reason.replaceAll('_', ' ').toLowerCase() : 'Saved price'}</small></div></li>)}</ol></details>
    </>}
  </section>;
}
