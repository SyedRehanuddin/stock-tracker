import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import type { Product } from '../lib/tracker';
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
export function Photo({ product, className = '', morph = true }: { product: Product; className?: string; morph?: boolean }) {
  const holder = useRef<HTMLSpanElement>(null), [state, setState] = useState<{ url: string | null; kind: 'clean' | 'plain' | 'failed' } | null>(null);
  const url = product.image_url, kind = !url ? 'failed' : state?.url === url ? state.kind : 'waiting';
  useEffect(() => {
    if (!url) return;
    let current = true;
    cleanPhoto(url).then(source => {
      if (!current) return;
      setState({ url, kind: source ? 'clean' : 'plain' });
      if (!source || !holder.current) return;
      const canvas = document.createElement('canvas');
      canvas.width = source.width; canvas.height = source.height;
      canvas.getContext('2d')?.drawImage(source, 0, 0);
      // A very small photo is not blown up into a blur.
      canvas.style.maxWidth = `min(100%, ${source.width * 3}px)`; canvas.style.maxHeight = `min(100%, ${source.height * 3}px)`;
      holder.current.replaceChildren(canvas);
    }, () => { if (current) setState({ url, kind: 'failed' }); });
    return () => { current = false; };
  }, [url]);
  const Drawing = drawings[product.asin] ?? drawings.parcel;
  return <span className={`photo photo-${kind} ${className}`} style={morph ? { viewTransitionName: 'photo-' + product.id } as CSSProperties : undefined} role="img" aria-label={product.name ?? 'Amazon product ' + product.asin}>
    {kind === 'failed' ? <Drawing /> : kind === 'plain' ? <img src={url!} alt="" decoding="async" referrerPolicy="no-referrer" crossOrigin="anonymous" /> : <span ref={holder} className="photo-holder" />}
  </span>;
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
