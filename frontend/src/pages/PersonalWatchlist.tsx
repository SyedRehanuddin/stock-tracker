import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ArrowUpRight, Clock3, FlaskConical, Pencil, Plus, RefreshCw, Search, Trash2 } from 'lucide-react';
import { useAuth } from '../app/auth';
import { PersonalShell } from '../components/PersonalShell';
import { ProductStudy } from '../components/ProductIllustration';
import { ProductImageFallback } from '../components/ProductMetadata';
import { PrivateHistoryAddress } from '../components/PrivateHistoryAddress';
import { WatchlistEditor, type WatchlistEdit } from '../components/WatchlistEditor';
import { WatchlistTrackingEditor } from '../components/WatchlistTrackingEditor';
import { Brand, EmptyState, PageFrame, ThemeToggle } from '../components/ui';
import { AuthError } from '../lib/browser-auth';
import type { CatalogItem, EntryResponse, TrackingPatch } from '../lib/contracts';
import { fullTime, productName } from '../lib/model';
import { configuredInterval, deliveryLabel, isClairEntry, type ManagedEntry, type WatchlistData } from '../lib/watchlist';
import '../styles/personal-dashboard.css';
import '../styles/personal-watchlist.css';

type Resource = { status: 'loading' } | { status: 'error'; error: AuthError } | { status: 'ready'; data: WatchlistData };
type Edit = WatchlistEdit | {kind:'tracking';entry:ManagedEntry};
const failure = (e: unknown) => e instanceof AuthError ? e : new AuthError('unavailable', 'Your watchlist could not load. No sample records are shown.');
function CollectionFrame({embedded,children}:{embedded:boolean;children:ReactNode}) {
  return embedded ? <>{children}</> : <PersonalShell current="watchlist">{children}</PersonalShell>;
}
export function OwnerWatchlist({ owner, verifying, onPreview, embedded=false, details, onCollection }: { owner: string; verifying: boolean; onPreview: (entry: ManagedEntry) => void; embedded?: boolean; details?: (entry: ManagedEntry) => ReactNode; onCollection?: (data: WatchlistData) => void }) {
  const { loadWatchlist, watchlistActions, rejectRead } = useAuth();
  const [resource, setResource] = useState<Resource>({ status: 'loading' }), [attempt, setAttempt] = useState(0);
  const [query, setQuery] = useState(''), [notice, setNotice] = useState('');
  const [page,setPage]=useState(0);
  const [edit, setEdit] = useState<Edit | null>(null), [busy, setBusy] = useState(false), [writeError, setWriteError] = useState<AuthError | null>(null), [locked, setLocked] = useState(false);
  const [retryAt, setRetryAt] = useState(0), [now, setNow] = useState(Date.now);
  const mutation = useRef<AbortController | null>(null);
  useEffect(() => () => mutation.current?.abort(), []);
  useEffect(()=>{
    if(verifying&&mutation.current){
      mutation.current.abort();mutation.current=null;setBusy(false);setLocked(true);
      setWriteError(new AuthError('uncertain','Session verification interrupted the save. Reload your watchlist before another change; it was not retried.'));
    }
  },[verifying]);
  useEffect(() => {
    if (verifying || resource.status !== 'loading') return;
    const controller = new AbortController();
    void loadWatchlist(controller.signal).then(data => { if (!controller.signal.aborted) { setResource({ status: 'ready', data }); onCollection?.(data); } }).catch((e: unknown) => {
      if (controller.signal.aborted) return;
      const error = failure(e); rejectRead(owner,error); setResource({ status: 'error', error });
      if (error.retryAfterSeconds) setRetryAt(error.occurredAt + error.retryAfterSeconds * 1000);
    });
    return () => controller.abort();
  }, [attempt, owner, verifying, loadWatchlist, rejectRead, onCollection]);
  useEffect(() => {
    if (retryAt <= Date.now()) return;
    const timer = window.setInterval(() => setNow(Date.now()),1000); return () => clearInterval(timer);
  }, [retryAt]);
  const remaining = Math.max(0,Math.ceil((retryAt - now)/1000));
  function reload() {
    if (verifying || busy || Date.now() < retryAt) return;
    setEdit(null); setWriteError(null); setLocked(false); setResource({ status: 'loading' }); setAttempt(n=>n+1);
  }
  function open(value: Edit) { if (verifying || locked || busy || Date.now() < retryAt) return; setEdit(value); setWriteError(null); setNotice(''); }
  async function submit(product: CatalogItem | null, label: string, amazon?: { input: string; pin: string }, tracking?:TrackingPatch) {
    if (verifying || !edit || locked || mutation.current || remaining) return;
    const controller = new AbortController(); mutation.current = controller; setBusy(true); setWriteError(null);
    try {
      if(edit.kind==='tracking'){if(!tracking)return;await watchlistActions.updateTracking(edit.entry,tracking,owner,controller.signal);}
      else if (edit.kind === 'add') { if (amazon) await watchlistActions.addAmazon(amazon.input,amazon.pin,label,controller.signal); else { if (!product) return; await watchlistActions.add(product,label,controller.signal); } }
      else if (edit.kind === 'rename') await watchlistActions.rename(edit.entry,label,controller.signal);
      else await watchlistActions.remove(edit.entry.subscription_id,controller.signal);
      if (controller.signal.aborted) return;
      setNotice(edit.kind === 'tracking'?'Fictional tracking settings saved. No live monitoring was enabled.':edit.kind === 'add' ? 'Product added to your watchlist.' : edit.kind === 'rename' ? 'Personal label saved.' : 'Product removed from your watchlist.');
      setEdit(null); setResource({ status: 'loading' }); setAttempt(n=>n+1);
    } catch (e) {
      if (controller.signal.aborted) return;
      const error = failure(e); rejectRead(owner,error); setWriteError(error); setLocked(error.kind !== 'validation');
      if (error.retryAfterSeconds) setRetryAt(error.occurredAt + error.retryAfterSeconds * 1000);
    } finally { if (!controller.signal.aborted) { mutation.current = null; setBusy(false); } }
  }
  const data = resource.status === 'ready' ? resource.data : null;
  const needle = query.trim().toLocaleLowerCase();
  const visible = data?.entries.filter(entry => (entry.product.display_name+' '+(entry.label ?? '')+' '+entry.product.product_id).toLocaleLowerCase().includes(needle)) ?? [];
  const pageIndex=Math.min(page,Math.max(0,Math.ceil(visible.length/5)-1));
  const shown=embedded?visible.slice(pageIndex*5,pageIndex*5+5):visible;
  return <>{verifying && !embedded ? <WatchlistSessionGate /> : <CollectionFrame embedded={embedded}><div className="personal-watchlist"><PageFrame title="Your watchlist" description="Your collection, kept in order." preview={false} action={<>
    <button className="button button-secondary" disabled={busy || resource.status === 'loading' || remaining > 0} onClick={reload}><RefreshCw size={16} aria-hidden />{remaining ? `Wait ${remaining}s` : 'Refresh watchlist'}</button>
    <button className="button button-primary" disabled={busy || locked || !data || data.entries.length >= data.capacity || remaining > 0} onClick={()=>open({kind:'add'})}><Plus size={17} aria-hidden />Add product</button>
  </>}>
    <div className="personal-disclosure"><FlaskConical size={18} aria-hidden /><p><strong>{embedded ? "Private saved receipts · automatic monitoring is off." : "Your account · automatic monitoring is off."}</strong> {embedded ? "Prices below come only from saved Clair receipts. ASA live operations are paused; fictional data stays separate." : "Manage saved identities here. Authorized native prices and history stay in the separate private workspace."}</p></div>
    {locked && !edit && <div className="inline-error" role="alert"><p>{writeError?.message}</p><button className="button button-secondary" disabled={remaining>0} onClick={reload}>Reload watchlist before retrying</button></div>}
    {notice && <p className="watchlist-success" role="status">{notice}</p>}
    {resource.status === 'loading' ? <section className="panel personal-loading" role="status" aria-busy="true"><h2>Loading your watchlist</h2><p>Reading your products and configured tracking states.</p></section> : resource.status === 'error' ? <section className="panel personal-error" role="alert"><h2>Watchlist could not load</h2><p>{resource.error.message}</p><button className="button button-primary" disabled={remaining>0} onClick={reload}>{remaining ? `Wait ${remaining}s` : 'Retry watchlist'}</button></section> : data && <>
      <div className="owned-collection-summary"><span><strong>{data.entries.length}</strong> / {data.capacity} saved products</span><p>{data.entries.length >= data.capacity ? 'Current capacity reached. Existing subscriptions are preserved.' : `${data.capacity-data.entries.length} subscription slot${data.capacity-data.entries.length===1?'':'s'} remaining`}</p></div>
      <section className="panel owned-collection" aria-label="Your saved products">
        {data.entries.length === 0 ? <EmptyState title="Start your own collection" description="Save an Amazon India product and delivery PIN, or choose a fictional catalog product. The public demo stays separate." action={<button className="button button-secondary" disabled={locked || remaining>0} onClick={()=>open({kind:'add'})}>Choose a product</button>} /> : <>
          <div className="list-toolbar"><label className="search-input"><Search size={17} aria-hidden /><input type="search" aria-label="Search your watchlist" value={query} maxLength={120} placeholder="Search products or labels…" onChange={e=>{setQuery(e.target.value);setPage(0);}} /></label><span className="result-count" aria-live="polite">{visible.length} of {data.entries.length} products</span></div>
          {visible.length ? <div className="owned-product-list">{shown.map(entry=><article className="owned-product" key={entry.subscription_id} aria-label={productName(entry.product.display_name)}>
            <div className="personal-product-art">{entry.product.simulated ? <ProductStudy productId={entry.product.product_id} /> : <ProductImageFallback compact />}</div>
            <div className="owned-product-identity"><h2>{productName(entry.product.display_name)}</h2><p>{entry.label ?? 'No personal label'}</p><span className="meta">{entry.product.simulated ? entry.product.product_id+' · Fictional catalog' : deliveryLabel(entry)}</span></div>
            <div className="owned-product-settings"><span className={'personal-status personal-status-'+(entry.tracking.paused?'unknown':'available')}>{!entry.product.simulated ? 'Monitoring paused' : entry.tracking.paused?'Subscription paused':'Subscription active'}</span><span><Clock3 size={13} aria-hidden />{entry.product.simulated ? 'Configured: '+configuredInterval(entry.tracking.interval_seconds) : 'Desired: '+configuredInterval(entry.tracking.interval_seconds)+' · Automatic checks off'}</span><span>Saved since <time dateTime={entry.created_at}>{fullTime(entry.created_at)}</time></span>{details?.(entry)}</div>
            <div className="owned-product-actions"><button className="text-link" disabled={busy||locked||remaining>0} onClick={()=>open({kind:'tracking',entry})} aria-label={'Tracking settings for '+productName(entry.product.display_name)}>Tracking settings</button><>{!embedded && isClairEntry(entry) && <PrivateHistoryAddress subscription={entry.subscription_id} />}{(!embedded || isClairEntry(entry)) && <button className="text-link" onClick={()=>onPreview(entry)} aria-label={'View tracking for '+productName(entry.product.display_name)}>{embedded ? 'View saved history' : 'Offline tracking preview'}<ArrowUpRight size={14} aria-hidden /></button>}</><div><button className="icon-button" disabled={busy||locked || remaining>0} aria-label={'Edit label for '+productName(entry.product.display_name)} onClick={()=>open({kind:'rename',entry})}><Pencil size={16} aria-hidden /></button><button className="icon-button owned-remove" disabled={busy||locked || remaining>0} aria-label={'Remove '+productName(entry.product.display_name)} onClick={()=>open({kind:'remove',entry})}><Trash2 size={16} aria-hidden /></button></div></div>
          </article>)}</div> : <EmptyState title="No matching products" description="Try another product name or personal label." action={<button className="button button-secondary" onClick={()=>setQuery('')}>Clear search</button>} />}
        </>}
      </section>
      <>{embedded && visible.length>5 && <nav className="tracking-pagination" aria-label="Saved products pages"><button className="button button-secondary" disabled={pageIndex===0} onClick={()=>setPage(pageIndex-1)}>Previous products</button><span>Products {pageIndex*5+1}–{Math.min(pageIndex*5+5,visible.length)} of {visible.length}</span><button className="button button-secondary" disabled={(pageIndex+1)*5>=visible.length} onClick={()=>setPage(pageIndex+1)}>Next products</button></nav>}</><p className="owned-watchlist-note">Subscription states and intervals are saved settings, not evidence of a running stock check. Personal labels do not change product identity. {!embedded && <a className="text-link" href="#/dashboard">View saved check activity</a>}</p>

    </>}
  </PageFrame></div></CollectionFrame>}
    {edit && data && (edit.kind==='tracking'?<WatchlistTrackingEditor key={edit.entry.subscription_id} entry={edit.entry} suspended={verifying} busy={busy} error={writeError} locked={locked} retryDisabled={remaining>0} onClose={()=>{if(!busy)setEdit(null);}} onReload={reload} onSubmit={input=>void submit(null,'',undefined,input)}/>:<WatchlistEditor key={edit.kind+('entry' in edit?edit.entry.subscription_id:'')} edit={edit} suspended={verifying} entries={data.entries} owner={owner} busy={busy} error={writeError} locked={locked} retryDisabled={remaining>0} onRateLimit={setRetryAt} onClose={()=>{if(!busy)setEdit(null);}} onReload={reload} onSubmit={(product,label,amazon)=>void submit(product,label,amazon)} />)}
  </>;
}
function WatchlistSessionGate() {
  const auth=useAuth(), waiting=auth.checking||auth.busy||auth.status==='checking';
  return <div className="account-page"><header className="auth-header"><Brand /><ThemeToggle /></header><main className="account-main" id="main-content" tabIndex={-1}><h1 tabIndex={-1}>Your watchlist</h1><section className="panel account-panel" role="status" aria-busy={waiting}><h2>{waiting?'Checking your session':'Check your session'}</h2><p>Your collection stays hidden until secure account access is confirmed.</p>{auth.error&&<p role="alert">{auth.error.message}</p>}<button className="button button-secondary" disabled={waiting||auth.error?.kind==='https-required'} onClick={()=>void auth.refresh()}>Check session</button><a className="text-link" href="#/login">Sign in</a></section></main></div>;
}
export function PersonalWatchlist({onPreview}:{onPreview:(entry:EntryResponse)=>void}) {
  const auth=useAuth();
  if(auth.status!=='authenticated'||!auth.account||auth.busy||auth.needsCheck)return <WatchlistSessionGate />;
  return <OwnerWatchlist key={auth.account.id} owner={auth.account.id} verifying={auth.checking} onPreview={onPreview} />;
}
