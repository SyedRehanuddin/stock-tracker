import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from 'react';
import { flushSync } from 'react-dom';
import { shopOf, type Product } from '../lib/tracker';
import { answer, type Tone } from './answer';
import { cutout, paperOf } from './cutouts';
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
  const { words } = answer(product);
  return <span key={words} className={'answer ' + className}>{words}</span>;
}

/** The shop's own photo, whole and never cut, on a place in the colour of its background (`photo-paper`). The demo products have a picture
    without a background. With `whole` they do not use it, so that every product of an account looks the same. `cut` is the same photo without
    its background, which the server has made. A drawing when no photo can be loaded. */
export function Photo({ product, className = '', morph = true, whole = false, cut = null }: { whole?: boolean; cut?: string | null; product: Pick<Product, 'id' | 'asin' | 'name' | 'image_url'>; className?: string; morph?: boolean }) {
  const [state, setState] = useState<{ url: string; width: number; height: number; paper: string | null } | null>(null), [closed, setClosed] = useState<string | null>(null), [gone, setGone] = useState<string | null>(null), [shown, setShown] = useState(cut), [just, setJust] = useState(false);
  // A cut-out that is finished while the page is open takes the card's place in one soft change, once it has loaded.
  useEffect(() => {
    if (cut === shown) return;
    if (!cut) { setShown(null); return; }
    const next = new Image(); let later = 0;
    const change = () => {
      // A change of the page would let go of the target handle, so it waits for the hand.
      if (document.querySelector(':active')) { later = window.setTimeout(change, 400); return; }
      const show = () => flushSync(() => { setState({ url: cut, width: next.naturalWidth, height: next.naturalHeight || 1, paper: null }); setShown(cut); setJust(true); });
      if (!document.startViewTransition || calm() || document.hidden) show(); else document.startViewTransition(show).ready.catch(() => { /* Another change took over. */ });
    };
    next.onload = change; next.src = cut;
    return () => { next.onload = null; window.clearTimeout(later); };
  }, [cut, shown]);
  // Without a width the photo did not load.
  const made = shown === gone ? null : shown, ready = made ?? (whole ? null : cutout(product.image_url)), url = ready ?? product.image_url, now = state?.url === url ? state : null, kind = !url || now?.width === 0 ? 'failed' : now ? 'ready' : 'waiting';
  const paper = whole && !made || !ready && (kind === 'waiting' || kind === 'ready' && now!.paper !== null), Drawing = drawings[product.asin] ?? drawings.none;
  // A photo with a place around it travels together with that place. A cut-out that takes the place of the card appears by itself.
  const name = morph && !(made && just) && { viewTransitionName: 'photo-' + product.id };
  return <span className={`photo photo-${kind} ${paper ? 'photo-paper' : 'photo-free'}${made && just ? ' photo-just' : ''} ${className}`} style={paper ? { ...name, ...(now?.paper && { '--paper': now.paper }) } as CSSProperties : undefined} role="img" aria-label={product.name ?? `${shopOf(product.asin)} product ${product.asin}`}>
    <span className="photo-holder" style={{ ...(!paper && name), ...(kind === 'ready' && { '--ratio': now!.width / now!.height, '--pixels': now!.width + 'px' }) } as CSSProperties}>
      {kind === 'failed' ? <Drawing /> : <img key={url + String(closed === url)} src={url!} alt="" decoding="async" referrerPolicy="no-referrer" crossOrigin={closed === url ? undefined : 'anonymous'}
        onLoad={({ currentTarget }) => setState({ url: url!, width: currentTarget.naturalWidth, height: currentTarget.naturalHeight || 1, paper: ready ? null : paperOf(currentTarget) })}
        onError={() => { if (made) setGone(made); else if (closed === url) setState({ url: url!, width: 0, height: 1, paper: null }); else setClosed(url); }} />}
    </span>
  </span>;
}

const leaning = '.photo-paper, .photo-free .photo-holder';
/** The photo leans a little towards the pointer, as if it stood there. Only with a mouse: a finger covers it. */
export const lean = {
  onPointerMove(event: PointerEvent<HTMLElement>) {
    if (event.pointerType !== 'mouse' || calm()) return;
    const box = event.currentTarget.getBoundingClientRect(), x = (event.clientX - box.left) / box.width * 2 - 1, y = (event.clientY - box.top) / box.height * 2 - 1;
    const holder = event.currentTarget.querySelector<HTMLElement>(leaning);
    if (holder) holder.style.rotate = `${(-y).toFixed(2)} ${x.toFixed(2)} 0 ${(Math.min(1, Math.hypot(x, y)) * 16).toFixed(1)}deg`;
  },
  onPointerLeave(event: PointerEvent<HTMLElement>) { event.currentTarget.querySelector<HTMLElement>(leaning)?.style.removeProperty('rotate'); },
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
