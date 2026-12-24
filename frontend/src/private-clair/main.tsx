import { StrictMode, useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { createRoot } from 'react-dom/client';
import { ArrowLeft, RefreshCw } from 'lucide-react';
import { AuthProvider, useAuth } from '../app/auth';
import { ThemeProvider } from '../app/theme';
import { Brand, ThemeToggle } from '../components/ui';
import { TrackingHistory } from '../components/TrackingHistory';
import { OwnerWatchlist } from '../pages/PersonalWatchlist';
import { fullTime, statusLabel } from '../lib/model';
import { formatINR } from '../lib/tracking';
import { AuthError } from '../lib/browser-auth';
import { isSubscriptionId } from '../lib/dashboard-contracts';
import { isClairEntry, type ManagedEntry, type WatchlistData } from '../lib/watchlist';
import { createPrivateClairClient, ownedNativeFirstPage } from './client';
import { replaceHistoryPage, type NativeHistoryPage, type PageDirection } from './history-pages';
import { NativeAlerts,NativeAlertStatus } from './NativeAlerts';
import { MonitoringWorkspace } from './MonitoringWorkspace';
import { ProductImageFallback, ProductMetadataFields, SavedReceiptTime } from '../components/ProductMetadata';
import { metadataPresentation } from '../lib/product-presentation';
import '../styles/tokens.css';
import '../styles/app.css';
import '../styles/personal-dashboard.css';
import '../styles/tracking.css';
import './private.css';

const client = createPrivateClairClient();
type Saved = { status: 'loading' } | { status: 'error'; error: AuthError } | { status: 'ready'; history: NativeHistoryPage | null };
function useSavedReceipts(entry: ManagedEntry, verifying=false) {
  const auth=useAuth(), owner=auth.account!.id;
  const [resource,setResource]=useState<Saved>({status:'loading'}),[retry,setRetry]=useState(0);
  const [paging,setPaging]=useState(false),[pageError,setPageError]=useState<AuthError|null>(null),[lastDirection,setLastDirection]=useState<PageDirection|'latest'>('latest');
  const pageController=useRef<AbortController|null>(null);
  const id=entry.subscription_id, asin=entry.product.product_id, region=entry.product.context.delivery_region;
  useEffect(()=>{
    if (!isClairEntry(entry)) return;
    const controller=new AbortController();
    setResource({status:'loading'});setPageError(null);
    void ownedNativeFirstPage(client,entry,controller.signal).then(history=>{if(!controller.signal.aborted)setResource({status:'ready',history});}).catch((e:unknown)=>{
      if(controller.signal.aborted)return;
      const error=e instanceof AuthError?e:new AuthError('unavailable','Saved Clair receipts could not load. No sample data was substituted.');
      setResource({status:'error',error});auth.rejectRead(owner,error);
    });
    return ()=>{controller.abort();pageController.current?.abort();};
    // Identity/context is immutable; label and routine session refresh do not reload receipts.
  },[id,asin,region,owner,retry,auth.rejectRead]);
  useEffect(()=>{if(verifying){pageController.current?.abort();pageController.current=null;setPaging(false);}},[verifying]);
  async function navigate(direction:PageDirection|'latest'){
    if(verifying||paging||resource.status!=='ready'||!resource.history)return;
    const current=resource.history,cursor=direction==='older'?current.next_cursor:direction==='newer'?current.previous_cursor:undefined;
    if(cursor===null)return;
    pageController.current?.abort();const controller=new AbortController();pageController.current=controller;setPaging(true);setPageError(null);setLastDirection(direction);
    try{
      if(direction!=='latest'&&Date.parse(current.snapshot_expires_at)<=Date.now())throw new AuthError('validation','This browsing snapshot has expired. Reload the latest snapshot to continue.');
      const next=await client.historyPage(id,current,cursor,controller.signal);
      const history=direction==='latest'?next:replaceHistoryPage(current,next,direction);
      if(!controller.signal.aborted)setResource({status:'ready',history});
    }catch(e){if(!controller.signal.aborted){const error=e instanceof AuthError?e:new AuthError('invalid-response','Saved browsing data could not be validated. Reload the latest snapshot.');setPageError(error);auth.rejectRead(owner,error);}}
    finally{if(!controller.signal.aborted){setPaging(false);pageController.current=null;}}
  }
  return {resource,paging,pageError,lastDirection,navigate,reload:()=>{pageController.current?.abort();setPaging(false);setPageError(null);setResource({status:'loading'});setRetry(n=>n+1);}};
}
function summaryOf(data:NativeHistoryPage){return {latest:data.latest_point,lastSuccessful:data.last_successful_point,lastSuccessfulPrice:data.last_successful_price_point};}
function ReceiptSummary({entry,alertsRevision}:{entry:ManagedEntry;alertsRevision:number}) {
  const {resource,reload}=useSavedReceipts(entry);
  if(!isClairEntry(entry))return <p className="native-row-note">{entry.product.simulated?'Fictional catalog · no real INR receipts':'ASA live operations paused · GENERAL history stays separate'}</p>;
  if(resource.status==='loading')return <p role="status" className="native-row-note">Reading saved price…</p>;
  if(resource.status==='error')return <div className="native-row-note" role="alert"><p>{resource.error.message}</p><button className="text-link" onClick={reload}>Retry saved receipt</button></div>;
  const summary=resource.history?summaryOf(resource.history):null;
  return <div className="native-row-receipt"><strong>{formatINR(summary?.latest?.price??null)}</strong><span>{summary?.latest?statusLabel[summary.latest.availability]+' at last saved check':'Awaiting first saved check'}</span>
    {summary?.lastSuccessful&&<span>Last successful check <time dateTime={summary.lastSuccessful.check_completed_at}>{fullTime(summary.lastSuccessful.check_completed_at)}</time></span>}
    {summary?.latest?.price===null&&summary.lastSuccessfulPrice&&<span>Last successful saved price {formatINR(summary.lastSuccessfulPrice.price)}</span>}
    <small>Amazon India · Saved receipt, not a current market quote</small><span>Reference price and rating unavailable for display</span>{resource.history&&<NativeAlertStatus subscription={entry.subscription_id} scope={resource.history} revision={alertsRevision}/>}</div>;
}
function ReceiptHistory({entry,onBack,verifying,onAlertSaved}:{entry:ManagedEntry;onBack:()=>void;verifying:boolean;onAlertSaved:()=>void}) {
  const {resource,reload,paging,pageError,lastDirection,navigate}=useSavedReceipts(entry,verifying);
  const data=resource.status==='ready'?resource.history:null;
  const summary=data?summaryOf(data):null;
  return <div className="native-history-page">
    <div className="native-history-toolbar"><button className="text-link" onClick={onBack}><ArrowLeft size={17} aria-hidden/>Back to watchlist</button><button className="button button-secondary" disabled={resource.status==='loading'} onClick={reload}><RefreshCw size={15} aria-hidden/>Reload saved history</button></div>
    <section className="panel native-context"><div className="native-product-heading"><ProductImageFallback compact /><div><span className="eyebrow">CLAIR / AMAZON INDIA</span><h1 tabIndex={-1}>{entry.label??entry.product.product_id}</h1><p>{entry.product.product_id} · Delivery PIN {entry.product.context.delivery_region?.slice(4)}</p><p className="product-title-state">{entry.label?'Your personal label · ':''}Source title unavailable for display</p><span className="neutral-chip">Monitoring paused</span></div></div><p className="muted">Owner-authorized HTTPS receipts only. Reload reads PostgreSQL; it never checks Amazon.</p></section>
    {resource.status==='loading'&&<section className="panel native-loading" role="status" aria-busy="true"><h2>Loading saved history</h2><p>Reading this product’s separate PIN and comparison context.</p></section>}
    {resource.status==='error'&&<section className="panel" role="alert"><h2>Saved history could not load</h2><p>{resource.error.message}</p><button className="button button-secondary" onClick={reload}>Retry saved history</button></section>}
    {resource.status==='ready'&&<>
      <section className="panel native-latest" aria-label="Latest saved receipt"><div><span>Saved selling price · INR</span><strong>{formatINR(summary?.latest?.price??null)}</strong><p>{summary?.latest?statusLabel[summary.latest.availability]+' at the saved check':'No saved observation yet'}</p><SavedReceiptTime received={summary?.latest?.check_completed_at??null}/></div><dl>
        <div><dt>Last attempted check</dt><dd>{summary?.latest?<time dateTime={summary.latest.check_completed_at}>{fullTime(summary.latest.check_completed_at)}</time>:'Not recorded'}</dd></div>
        <div><dt>Last successful check</dt><dd>{summary?.lastSuccessful?<time dateTime={summary.lastSuccessful.check_completed_at}>{fullTime(summary.lastSuccessful.check_completed_at)}</time>:'Not recorded'}</dd></div>
        {summary?.latest?.price===null&&summary.lastSuccessfulPrice&&<div><dt>Last successful saved price</dt><dd>{formatINR(summary.lastSuccessfulPrice.price)} · <time dateTime={summary.lastSuccessfulPrice.check_completed_at}>{fullTime(summary.lastSuccessfulPrice.check_completed_at)}</time></dd></div>}
        <div><dt>Marketplace / delivery</dt><dd>Amazon India / PIN {entry.product.context.delivery_region?.slice(4)}</dd></div>
      </dl></section>
      <section className="panel native-metadata" aria-label="Product metadata and permissions"><ProductMetadataFields view={metadataPresentation('NATIVE_HTTPS',null)}/></section>
      <section className="panel native-extrema" aria-label="Complete snapshot price range"><div><span>Lowest tracked · complete snapshot</span><strong>{formatINR(data?.extrema.lowest??null)}</strong></div><div><span>Highest tracked · complete snapshot</span><strong>{formatINR(data?.extrema.highest??null)}</strong></div><div><span>Complete snapshot observations</span><strong>{data?.extrema.observation_count??0}</strong><small>{data?.extrema.price_count??0} comparable saved prices</small></div></section>
      <p className="tracking-caption">Tracked lows and highs come only from saved comparable receipts. They are separate from MRP, list price and provider-advertised historical prices.</p>
      {data&&<nav className="native-page-navigation panel" aria-label="Saved history pages" aria-busy={paging}>
        <div aria-live="polite" role="status"><strong>{paging?'Loading saved page…':data.items.length?`Checks #${data.items[0].sequence}–#${data.items.at(-1)!.sequence} · ${data.items.length} loaded`:'No saved checks'}</strong>{data.items.length>0&&<span><time dateTime={data.items[0].check_completed_at}>{fullTime(data.items[0].check_completed_at)}</time> to <time dateTime={data.items.at(-1)!.check_completed_at}>{fullTime(data.items.at(-1)!.check_completed_at)}</time></span>}<small>One page of this snapshot · up to 100 checks</small></div>
        <div className="native-page-buttons"><button className="button button-secondary" disabled={paging||verifying||!data.next_cursor||pageError?.kind==='validation'} onClick={()=>void navigate('older')}>Older</button><button className="button button-secondary" disabled={paging||verifying||!data.previous_cursor||pageError?.kind==='validation'} onClick={()=>void navigate('newer')}>Newer</button><button className="button button-secondary" disabled={paging||verifying} onClick={()=>void navigate('latest')}>Latest</button></div>
        {pageError&&<div role="alert"><p>{pageError.message}</p>{pageError.kind!=='validation'&&<button className="text-link" disabled={paging} onClick={()=>void navigate(lastDirection)}>Retry page</button>}</div>}
      </nav>}
      <TrackingHistory key={data?`${data.snapshot_sequence}:${data.items[0]?.sequence}`:'empty'} points={data?.items??[]} complete={!data?.next_cursor&&!data?.previous_cursor} descriptionText="Only the loaded page is charted. Use Older and Newer to browse the pinned snapshot."/>
      {data?.extrema.price_count===1&&<p className="tracking-caption">One saved price is a point, not a trend. No earlier prices are assumed.</p>}
      {summary?.latest?.availability==='UNKNOWN'&&<p className="native-limit-note">The latest check is unknown. Earlier successful receipts remain in history and are not presented as a new confirmed price.</p>}
      {data&&<NativeAlerts subscription={entry.subscription_id} scope={data} verifying={verifying} onSaved={onAlertSaved}/>}
      <details className="tracking-context-details panel"><summary>Receipt context and limits</summary><dl><div><dt>Provider / delivery</dt><dd>Clair / PIN {entry.product.context.delivery_region?.slice(4)}</dd></div><div><dt>Comparison baseline</dt><dd>{data?.baseline??'No saved context'}</dd></div><div><dt>Snapshot</dt><dd>{data?'#'+data.snapshot_sequence:'Not recorded'} · 100 checks per page{data&&<> · Expires <time dateTime={data.snapshot_expires_at}>{fullTime(data.snapshot_expires_at)}</time>. Latest starts a fresh snapshot.</>}</dd></div><div><dt>Source</dt><dd>Saved NATIVE_HTTPS receipts. Amazon source freshness is not independently verified. No ASA, demo or offline-fixture points are combined.</dd></div></dl></details>
    </>}
  </div>;
}
function initialSelection() {
  const id=new URLSearchParams(location.hash.slice(1)).get('subscription')??'';
  return isSubscriptionId(id)?id:'';
}
function OwnedReceipts({verifying}:{verifying:boolean}) {
  const auth=useAuth(),[collection,setCollection]=useState<WatchlistData|null>(null),[chosen,setChosen]=useState(initialSelection);
  const [alertsRevision,setAlertsRevision]=useState(0);
  const [view,setView]=useState<'watchlist'|'monitoring'>('watchlist');
  const alertSaved=useCallback(()=>setAlertsRevision(n=>n+1),[]);
  useEffect(()=>{const change=()=>setChosen(initialSelection());window.addEventListener('hashchange',change);return()=>window.removeEventListener('hashchange',change);},[]);
  const focusRoot=useRef<HTMLDivElement>(null);
  const selected=collection?.entries.find(e=>e.subscription_id===chosen&&isClairEntry(e));
  const selectedId=selected?.subscription_id;
  useEffect(()=>{
    const frame=requestAnimationFrame(()=>{focusRoot.current?.querySelector<HTMLElement>(view==='monitoring'?'.monitor-hero h1':selectedId?'.native-history-page h1':'.native-collection h1')?.focus();});
    return ()=>cancelAnimationFrame(frame);
  },[chosen,selectedId,view]);
  function choose(id:string) {setChosen(id);history.replaceState(null,'',id?'#subscription='+id:location.pathname);}
  const clair=collection?.entries.filter(isClairEntry)??[];
  return <div ref={focusRoot}>
    <nav className="monitor-tabs" aria-label="Private workspace"><button className="button button-secondary" aria-pressed={view==='watchlist'} onClick={()=>setView('watchlist')}>Watchlist & history</button><button className="button button-secondary" aria-pressed={view==='monitoring'} onClick={()=>setView('monitoring')}>Monitoring & notifications</button></nav>
    <div hidden={view!=='watchlist'} inert={view!=='watchlist'}>
    <div className="native-intro"><p>Private local workspace · No automatic checks or external notifications.</p>{collection&&clair.length>0&&<label>Owned Amazon subscription<select value={selected?.subscription_id??''} onChange={e=>choose(e.target.value)}><option value="">Your watchlist</option>{clair.map(e=><option key={e.subscription_id} value={e.subscription_id}>{e.label??e.product.product_id} · {e.product.context.delivery_region}</option>)}</select></label>}</div>
    <div hidden={!!selected} inert={!!selected} className="native-collection"><OwnerWatchlist owner={auth.account!.id} verifying={verifying} embedded onPreview={e=>choose(e.subscription_id)} onCollection={setCollection} details={entry=><ReceiptSummary entry={entry} alertsRevision={alertsRevision}/>}/>
    </div>
    {selected&&<ReceiptHistory key={auth.account!.id+selected.subscription_id} entry={selected} onBack={()=>choose('')} verifying={verifying} onAlertSaved={alertSaved}/>}
    </div>
    {view==='monitoring'&&<MonitoringWorkspace entries={collection?.entries??[]} verifying={verifying}/>}
  </div>;
}
function Screen() {
  const auth=useAuth(),[email,setEmail]=useState(''),[password,setPassword]=useState('');
  const [now,setNow]=useState(Date.now);
  const verifying=auth.status==='checking'||auth.checking||auth.busy||auth.needsCheck;
  const remaining=Math.max(0,Math.ceil((auth.retryAt-now)/1000));
  useEffect(()=>{
    if(auth.retryAt<=Date.now())return;
    const timer=window.setInterval(()=>setNow(Date.now()),1000);
    return()=>window.clearInterval(timer);
  },[auth.retryAt]);
  async function login(e:FormEvent){e.preventDefault();if(verifying||auth.retryAt>Date.now())return;const secret=password;setPassword('');await auth.login({email,password:secret});}
  const owned=auth.status==='authenticated'&&auth.account!==null;
  return <div className="native-shell"><a className="skip-link" href="#main-content" onClick={e=>{e.preventDefault();document.getElementById('main-content')?.focus();}}>Skip to content</a><header className="native-header"><Brand href="/clair-private/" label="StockTracker V2 private watchlist"/><div><span className="neutral-chip">Private local workspace</span><ThemeToggle/>{auth.account&&<button className="button button-secondary" onClick={()=>void auth.logout()}>Sign out</button>}</div></header>
    <main className="tracking-page" id="main-content" tabIndex={-1}>
      {auth.error&&<p role="alert">{auth.error.message}</p>}{auth.notice&&<p role="status">{auth.notice}</p>}
      {verifying&&<p role="status">Checking your secure session…</p>}
      {auth.needsCheck&&!auth.checking&&!auth.busy&&<button className="button button-secondary" onClick={()=>void auth.refresh()}>Check session</button>}
      {owned?<div className="native-owned" hidden={verifying} inert={verifying}><OwnedReceipts key={auth.account!.id} verifying={verifying}/></div>:!verifying&&<form className="panel native-login" onSubmit={e=>void login(e)} aria-busy={auth.busy}><h1>Sign in privately</h1><p>Use your existing StockTracker account over trusted local HTTPS.</p>{remaining>0&&<p role="status">Try again in {remaining} seconds.</p>}<label>Email<input type="email" autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={254} disabled={remaining>0} required value={email} onChange={e=>setEmail(e.target.value)}/></label><label>Password<input type="password" autoComplete="current-password" maxLength={256} disabled={remaining>0} required value={password} onChange={e=>setPassword(e.target.value)}/></label><button className="button button-primary" disabled={remaining>0} type="submit">Sign in</button><button className="button button-secondary" type="button" onClick={()=>void auth.refresh()}>Check session</button></form>}
    </main></div>;
}
createRoot(document.getElementById('root')!).render(<StrictMode><ThemeProvider><AuthProvider><Screen/></AuthProvider></ThemeProvider></StrictMode>);
