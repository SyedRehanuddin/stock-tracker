import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from 'react';
import { shopOf, type Product } from '../lib/tracker';
import { answer, type Tone } from './answer';
import { cleanPhoto } from './cutout';
import { drawings } from './drawings';

export const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

/** An area filled with the colour of the answer. A new colour spreads out from the target handle. */
export function Field({ tone, children, className = '', as: Tag = 'section', ...rest }: { tone: Tone; children: ReactNode; className?: string; as?: 'section' | 'div' | 'main'; 'aria-label'?: string; 'aria-labelledby'?: string }) {
  const box = useRef<HTMLElement>(null), flood = useRef<HTMLDivElement>(null), running = useRef<{ animation: Animation; to: Tone } | null>(null);
  const [base, setBase] = useState(tone);
  useLayoutEffect(() => {
    const now = running.current;
    if (now?.to === tone) { if (now.animation.playbackRate < 0) now.animation.reverse(); return; }
    if (tone === base) { if (now && now.animation.playbackRate > 0) now.animation.reverse(); return; }
    now?.animation.cancel();
    running.current = null;
    const area = box.current, layer = flood.current;
    if (!area || !layer || calm()) { setBase(tone); return; }
    const frame = area.getBoundingClientRect(), start = (area.querySelector('[data-origin]') ?? area).getBoundingClientRect();
    const x = start.left + start.width / 2 - frame.left, y = start.top + start.height / 2 - frame.top;
    const radius = Math.hypot(Math.max(x, frame.width - x), Math.max(y, frame.height - y));
    layer.dataset.tone = tone;
    const animation = layer.animate([{ clipPath: `circle(0px at ${x}px ${y}px)` }, { clipPath: `circle(${radius}px at ${x}px ${y}px)` }], { duration: 820, easing: 'cubic-bezier(.3,.1,.2,1)', fill: 'both' });
    running.current = { animation, to: tone };
    animation.onfinish = () => {
      const grown = animation.playbackRate > 0;
      running.current = null;
      if (grown) setBase(tone); else { delete layer.dataset.tone; animation.cancel(); }
    };
  }, [tone, base]);
  useLayoutEffect(() => {
    // The base colour has caught up, so the spreading layer can go.
    if (!running.current && flood.current) { flood.current.getAnimations().forEach(animation => animation.cancel()); delete flood.current.dataset.tone; }
  }, [base]);
  useEffect(() => () => { running.current?.animation.cancel(); running.current = null; }, []);
  return <Tag ref={box as never} className={'field ' + className} data-tone={base} {...rest}><div className="flood" ref={flood} aria-hidden />{children}</Tag>;
}

export function AnswerWords({ product, className = '' }: { product: Product; className?: string }) {
  const { words, width } = answer(product);
  return <span key={words} className={'answer ' + className} style={{ '--wide': width + '%' } as CSSProperties}>{words}</span>;
}

/** Amazon's own photo without its white background, or a drawing when it cannot be loaded. */
export function Photo({ product, className = '', morph = true }: { product: Pick<Product, 'id' | 'asin' | 'name' | 'image_url'>; className?: string; morph?: boolean }) {
  const holder = useRef<HTMLSpanElement>(null), [state, setState] = useState<{ url: string | null; kind: 'clean' | 'plain' | 'failed' } | null>(null), [bare, setBare] = useState(false), [ratio, setRatio] = useState(1);
  const url = product.image_url, kind = !url ? 'failed' : state?.url === url ? state.kind : 'waiting';
  useEffect(() => {
    if (!url) return;
    let current = true;
    cleanPhoto(url).then(source => {
      if (!current) return;
      setState({ url, kind: source?.clean ? 'clean' : 'plain' });
      setBare(!source);
      if (source) setRatio(source.canvas.width / source.canvas.height);
      if (!source || !holder.current) return;
      const { canvas: { width, height } } = source, canvas = document.createElement('canvas');
      canvas.width = width; canvas.height = height;
      canvas.getContext('2d')?.drawImage(source.canvas, 0, 0);
      // A very small photo is not blown up into a blur.
      canvas.style.maxWidth = `min(100%, ${width * 3}px)`; canvas.style.maxHeight = `min(100%, ${height * 3}px)`;
      holder.current.replaceChildren(canvas);
    }, () => { if (current) setState({ url, kind: 'failed' }); });
    return () => { current = false; };
  }, [url]);
  const Drawing = drawings[product.asin] ?? drawings.parcel;
  return <span className={`photo photo-${kind} ${className}`} style={morph ? { viewTransitionName: 'photo-' + product.id } as CSSProperties : undefined} role="img" aria-label={product.name ?? `${shopOf(product.asin)} product ${product.asin}`}>
    {kind === 'failed' ? <Drawing /> : kind === 'plain' && bare ? <img src={url!} alt="" decoding="async" referrerPolicy="no-referrer" crossOrigin="anonymous" /> : <span ref={holder} className="photo-holder" style={{ '--wide': Math.sqrt(ratio).toFixed(3), '--tall': Math.sqrt(1 / ratio).toFixed(3) } as CSSProperties} />}
  </span>;
}

/** The photo leans a little towards the pointer, as if it stood there. Only with a mouse: a finger covers it. */
export const lean = {
  onPointerMove(event: PointerEvent<HTMLElement>) {
    if (event.pointerType !== 'mouse' || calm()) return;
    const box = event.currentTarget.getBoundingClientRect(), x = (event.clientX - box.left) / box.width * 2 - 1, y = (event.clientY - box.top) / box.height * 2 - 1;
    const holder = event.currentTarget.querySelector<HTMLElement>('.photo-holder');
    if (holder) holder.style.rotate = `${(-y).toFixed(2)} ${x.toFixed(2)} 0 ${(Math.min(1, Math.hypot(x, y)) * 16).toFixed(1)}deg`;
  },
  onPointerLeave(event: PointerEvent<HTMLElement>) { event.currentTarget.querySelector<HTMLElement>('.photo-holder')?.style.removeProperty('rotate'); },
};

/** The line from the logo as the ground of a page without prices. It goes on, reaches its target, or breaks off. */
export type GroundLine = 'open' | 'done' | 'cut' | 'draw';
const grounds: Record<GroundLine, { path: string; end: [number, number] }> = {
  open: { path: 'M0 420H130V250H310V520H470V340H640V610H830V450H1000', end: [100, 45] },
  draw: { path: 'M0 420H130V250H310V520H470V340H640V610H830V450H1000', end: [100, 45] },
  done: { path: 'M0 150H150V300H330V210H520V430H690V350H820V640H1000', end: [82, 64] },
  cut: { path: 'M0 300H170V480H350V260H520V560H640', end: [64, 56] },
};
export function Ground({ line = 'open' }: { line?: GroundLine }) {
  const { path, end } = grounds[line], last = path.slice(path.lastIndexOf('H') + 1);
  return <div className={'ground ground-' + line} aria-hidden><svg viewBox="0 0 1000 1000" preserveAspectRatio="none"><path className="stage-area" d={`${path}V1000H0Z`} /><path className="stage-line" d={path} pathLength={1} />{line === 'done' && <path className="ground-goal" d="M0 640H1000" />}</svg>
    {last && line !== 'open' && line !== 'draw' && <span style={{ left: end[0] + '%', top: end[1] + '%' }} />}</div>;
}

export function Notice({ children, tone = 'plain' }: { children: ReactNode; tone?: 'plain' | 'error' }) {
  return <p className={'notice notice-' + tone} role={tone === 'error' ? 'alert' : 'status'}>{children}</p>;
}
/** Words to paste somewhere else. */
export function CopyLine({ text, label }: { text: string; label: string }) {
  const field = useRef<HTMLInputElement>(null), [note, setNote] = useState('');
  async function copy() {
    try { await navigator.clipboard.writeText(text); setNote('Copied.'); }
    catch { field.current?.select(); setNote('Press Ctrl and C to copy it.'); }
  }
  return <><div className="copy-line"><input ref={field} readOnly value={text} aria-label={label} onFocus={event => event.target.select()} /><button type="button" className="button button-line" onClick={() => void copy()}>Copy</button></div><p className="small" role="status">{note}</p></>;
}
