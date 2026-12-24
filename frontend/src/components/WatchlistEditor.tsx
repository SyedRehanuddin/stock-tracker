import { useEffect, useState, type FormEvent } from 'react';
import { useAuth } from '../app/auth';
import { AuthError } from '../lib/browser-auth';
import type { CatalogItem, EntryResponse } from '../lib/contracts';
import { catalogIdentity } from '../lib/watchlist-contracts';
import { productName } from '../lib/model';
import { deliveryLabel } from '../lib/watchlist';
import { Dialog } from './ui';

export type WatchlistEdit = { kind: 'add' } | { kind: 'rename' | 'remove'; entry: EntryResponse };
export function WatchlistEditor({ edit, entries, owner, busy, error, locked, retryDisabled, onClose, onReload, onSubmit, onRateLimit, suspended }: {
  edit: WatchlistEdit; entries: EntryResponse[]; owner: string; busy: boolean; error: AuthError | null; locked: boolean; retryDisabled: boolean;
  onClose: () => void; onReload: () => void; onSubmit: (product: CatalogItem | null, label: string, amazon?: { input: string; pin: string }) => void;
  onRateLimit: (deadline: number) => void;
  suspended: boolean;
}) {
  const { watchlistActions, rejectRead } = useAuth();
  const [label, setLabel] = useState(edit.kind === 'rename' ? edit.entry.label ?? '' : '');
  const [amazon, setAmazon] = useState(false), [input, setInput] = useState(''), [pin, setPin] = useState('');
  const [catalog, setCatalog] = useState<CatalogItem[] | null>(null), [catalogError, setCatalogError] = useState<AuthError | null>(null);
  const [attempt, setAttempt] = useState(0), [chosen, setChosen] = useState('');
  const [retryAt, setRetryAt] = useState(0), [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (retryAt <= Date.now()) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [retryAt]);
  useEffect(() => {
    if (edit.kind !== 'add' || suspended || catalog !== null || catalogError !== null) return;
    const controller = new AbortController();
    void watchlistActions.catalog(controller.signal).then(data => { if (!controller.signal.aborted) setCatalog(data); }).catch((e: unknown) => {
      if (controller.signal.aborted) return;
      const failure = e instanceof AuthError ? e : new AuthError('unavailable', 'The supported catalog could not load.');
      rejectRead(owner, failure); setCatalogError(failure);
      if (failure.retryAfterSeconds) { const deadline = failure.occurredAt + failure.retryAfterSeconds * 1000; setRetryAt(deadline); onRateLimit(deadline); }
    });
    return () => controller.abort();
  }, [edit.kind, attempt, owner, watchlistActions, rejectRead, onRateLimit, suspended, catalog, catalogError]);
  const saved = new Set(entries.map(entry => catalogIdentity(entry.product)));
  const available = catalog?.filter(product => !saved.has(catalogIdentity(product))) ?? [];
  const selection = available.find(product => catalogIdentity(product) === chosen) ?? available[0] ?? null;
  const title = edit.kind === 'add' ? 'Add product' : edit.kind === 'rename' ? 'Edit personal label' : 'Remove product';
  const remaining = Math.max(0, Math.ceil((retryAt - now) / 1000));
  function submit(event: FormEvent) { event.preventDefault(); if (!busy && !locked) onSubmit(selection, label, amazon ? { input, pin } : undefined); }
  return <Dialog open={!suspended} title={title} onClose={() => { if (!suspended) onClose(); }} dismissible={!busy} className="watchlist-editor">
    <form onSubmit={submit} aria-busy={busy}>
      {edit.kind === 'remove' ? <><p>Remove <strong>{productName(edit.entry.product.display_name)}</strong> from your watchlist?</p><p className="muted">{deliveryLabel(edit.entry)}</p><p className="muted">Only your subscription is removed. Shared product history stays intact.</p></> : <>
        {edit.kind === 'add' ? <>
          <div className="watchlist-input-modes" role="group" aria-label="Product source"><button type="button" className="button button-secondary" aria-pressed={!amazon} disabled={busy || locked} onClick={() => setAmazon(false)}>Fictional catalog</button><button type="button" className="button button-secondary" aria-pressed={amazon} disabled={busy || locked} onClick={() => setAmazon(true)}>Amazon India</button></div>
          {amazon ? <>
            <p className="muted" id="amazon-onboarding-help">Save a real product identity for a delivery PIN. Monitoring stays dormant: this does not fetch Amazon, verify delivery, or spend credits.</p>
            <label htmlFor="amazon-product">Amazon.in ASIN or product URL<input id="amazon-product" value={input} maxLength={2048} required disabled={busy || locked} autoComplete="off" autoCapitalize="none" spellCheck={false} aria-describedby="amazon-onboarding-help" onChange={e => setInput(e.target.value)} /></label>
            <label htmlFor="amazon-pin">Delivery PIN<input id="amazon-pin" value={pin} inputMode="numeric" pattern="[1-9][0-9]{5}" maxLength={6} minLength={6} required disabled={busy || locked} autoComplete="off" onChange={e => setPin(e.target.value)} /></label>
            <p className="muted">India only · Clair PIN-specific context. PIN syntax does not prove delivery availability.</p>
          </> : <><p className="muted">Choose from the supported fictional catalog.</p>
          {catalogError ? <div className="inline-error" role="alert"><p>{catalogError.message}</p><button type="button" className="button button-secondary" disabled={remaining > 0} onClick={() => { if (Date.now() < retryAt) return; setCatalogError(null); setAttempt(n => n + 1); }}>{remaining ? `Wait ${remaining}s` : 'Retry catalog'}</button></div> : catalog === null ? <p role="status">Loading supported products…</p> : available.length === 0 ? <p role="status">All supported catalog products are already on your watchlist.</p> : <><label htmlFor="watchlist-product">Catalog product</label><select id="watchlist-product" value={selection ? catalogIdentity(selection) : ''} disabled={busy || locked} onChange={e => setChosen(e.target.value)}>{available.map(product => <option key={catalogIdentity(product)} value={catalogIdentity(product)}>{productName(product.display_name)}</option>)}</select></>}</>}
        </> : <p>Make <strong>{productName(edit.entry.product.display_name)}</strong> easier to find with a label of your own.</p>}
        <label htmlFor="watchlist-label">Personal label (optional)<input id="watchlist-label" value={label} maxLength={240} disabled={busy || locked} onChange={e => setLabel(e.target.value)} aria-describedby="watchlist-label-help" autoComplete="off" /></label>
        <p id="watchlist-label-help" className="muted">Up to 120 characters. Leave empty to clear the label.</p>
      </>}
      {error && <div className="inline-error" role="alert"><p>{error.message}</p>{locked && <button type="button" className="button button-secondary" disabled={retryDisabled} onClick={onReload}>Reload watchlist before retrying</button>}</div>}
      <div className="watchlist-dialog-actions"><button type="button" className="button button-secondary" disabled={busy} onClick={onClose}>{edit.kind === 'remove' ? 'Keep product' : 'Cancel'}</button><button type="submit" className={'button ' + (edit.kind === 'remove' ? 'button-danger' : 'button-primary')} disabled={busy || locked || edit.kind === 'add' && (amazon ? !input.trim() || !/^[1-9][0-9]{5}$/.test(pin) : !selection)}>{busy ? 'Saving…' : edit.kind === 'add' ? 'Add to watchlist' : edit.kind === 'rename' ? 'Save label' : 'Remove from watchlist'}</button></div>
    </form>
  </Dialog>;
}
