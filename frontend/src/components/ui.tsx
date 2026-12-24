import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { ArrowRight, CircleAlert, Inbox, Moon, Sun, X } from 'lucide-react';
import { useTheme } from '../app/theme';

export function Brand({ href = '#/', label = 'StockTracker V2 overview' }: { href?: string; label?: string }) {
  return <a className="brand" href={href} aria-label={label}><span className="brand-mark" aria-hidden="true"><i /><i /><i /></span><span>StockTracker<span className="version">V2</span></span></a>;
}
export function ThemeToggle() {
  const { active, setPreference } = useTheme();
  return <button type="button" className="icon-button" aria-label={'Switch to ' + (active === 'light' ? 'dark' : 'light') + ' mode'} onClick={() => setPreference(active === 'light' ? 'dark' : 'light')}>
    {active === 'light' ? <Moon size={18} aria-hidden /> : <Sun size={18} aria-hidden />}
  </button>;
}
export function LinkButton({ href, children, primary = false }: { href: string; children: ReactNode; primary?: boolean }) {
  return <a className={'button ' + (primary ? 'button-primary' : 'button-secondary')} href={href}>{children}</a>;
}
export function Panel({ title, note, action, children, className = '' }: { title: string; note?: string; action?: ReactNode; children: ReactNode; className?: string }) {
  const id = useId();
  return <section className={'panel ' + className} aria-labelledby={id}>
    <div className="panel-heading"><div><h2 id={id}>{title}</h2>{note && <p>{note}</p>}</div>{action}</div>{children}
  </section>;
}
export function EmptyState({ title, description, action }: { title: string; description: string; action?: ReactNode }) {
  return <div className="empty-state"><Inbox size={28} strokeWidth={1.4} aria-hidden /><h3>{title}</h3><p>{description}</p>{action}</div>;
}
export function PageFrame({ title, description, action, children, preview = true }: { title: string; description: string; action?: ReactNode; children: ReactNode; preview?: boolean }) {
  const [state, setState] = useState('ready');
  return <>
    <div className="page-heading"><div><h1 tabIndex={-1}>{title}</h1><p>{description}</p></div><div className="heading-actions">{preview && <label className="preview-control"><span>Preview state</span><select aria-label="Preview state" value={state} onChange={e => setState(e.target.value)}>
      <option value="ready">Sample data</option><option value="loading">Loading</option><option value="empty">Empty</option><option value="error">Error</option>
    </select></label>}{action}</div></div>
    {state === 'ready' ? children : state === 'loading' ? <div className="panel skeleton" role="status" aria-label="Loading demo preview" aria-busy="true"><span className="sr-only">Loading demo preview</span>{[1, 2, 3, 4].map(n => <div key={n}><i /><b /></div>)}</div>
      : state === 'empty' ? <div className="panel"><EmptyState title="Nothing here yet" description="An illustrative empty state. Your account has not been connected." action={<button className="button button-secondary" onClick={() => setState('ready')}>Restore demo <ArrowRight size={16} aria-hidden /></button>} /></div>
        : <div className="panel error-state" role="alert"><CircleAlert size={24} aria-hidden /><h2>Preview could not load</h2><p>This is a deliberate error preview, not a failed request to your account.</p><button className="button button-secondary" onClick={() => setState('ready')}>Retry demo</button></div>}
  </>;
}
export function Dialog({ title, open, onClose, children, className = '', dismissible = true }: { title: string; open: boolean; onClose: () => void; children: ReactNode; className?: string; dismissible?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const dialog = ref.current;
    if (open && dialog && !dialog.open) dialog.showModal();
    if (!open && dialog?.open) dialog.close();
  }, [open]);
  return <dialog className={'dialog ' + className} ref={ref} aria-labelledby={id} onClose={onClose} onCancel={event => { if (!dismissible) event.preventDefault(); }} onKeyDown={event => {
    if (event.key !== 'Tab') return;
    const nodes = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]'))
      .filter(node => node.tabIndex >= 0 && node.getClientRects().length > 0 && getComputedStyle(node).visibility !== 'hidden');
    const first = nodes[0], last = nodes.at(-1);
    // Edge can move focus to the browser chrome at a native dialog boundary.
    // Keep Tab/Shift+Tab within our modal; Escape still closes it natively.
    if (first && last && ((event.shiftKey && document.activeElement === first) || (!event.shiftKey && document.activeElement === last))) {
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
    }
  }} onClick={e => {
    if (!dismissible || e.target !== e.currentTarget) return;
    const box = e.currentTarget.getBoundingClientRect();
    if (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom) onClose();
  }}>
    <div className="dialog-heading"><h2 id={id}>{title}</h2><button className="icon-button" aria-label={'Close ' + title} disabled={!dismissible} onClick={onClose}><X size={20} aria-hidden /></button></div>{children}
  </dialog>;
}
export function Switch({ label, checked, onChange }: { label: string; checked: boolean; onChange: (value: boolean) => void }) {
  return <button type="button" role="switch" aria-label={label} aria-checked={checked} className="switch" onClick={() => onChange(!checked)}><span /></button>;
}
