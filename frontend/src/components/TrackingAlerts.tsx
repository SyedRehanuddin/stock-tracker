import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Bell, Check, RefreshCw, Target } from 'lucide-react';
import { useAuth } from '../app/auth';
import { AuthError } from '../lib/browser-auth';
import { mergeDecisions, targetInput, retryDeadline, type Decision, type PreferenceInput, type Receipt, type DecisionKind } from '../lib/alert-contracts';
import type { TrackingScope } from '../lib/tracking-contracts';
import { formatINR } from '../lib/tracking';
import { fullTime } from '../lib/model';
import { Dialog } from './ui';
import '../styles/tracking-alerts.css';

const outcome: Record<DecisionKind,{title:string;description:string}> = {
 TARGET_PRICE:{title:'Target crossed',description:'Comparable saved prices crossed from above the target to at or below it.'},
 RESTOCK:{title:'Restock eligible',description:'Adjacent comparable observations changed from unavailable to available.'},
 ALREADY_MET:{title:'Already met',description:'The saved price was at or below the target. This is not a price-drop event.'},
 NO_ALERT:{title:'No alert',description:'This saved observation did not qualify for an alert.'},
};
const failure=(error:unknown)=>error instanceof AuthError?error:new AuthError('invalid-response','Offline alert data could not be validated.');
export function TrackingAlerts({subscription,scope,owner,verifying}:{subscription:string;scope:TrackingScope;owner:string;verifying:boolean}) {
 const {tracking}=useAuth();
 const api=useMemo(()=>({
  preferences:(signal:AbortSignal)=>tracking.preferences(subscription,scope,signal),
  decisions:(through:number|undefined,after:number,signal:AbortSignal)=>tracking.decisions(subscription,scope,through,after,signal),
  save:(input:PreferenceInput,signal:AbortSignal)=>tracking.savePreferences(subscription,scope,input,signal),
  merge:mergeDecisions,
 }),[tracking,subscription,scope]);
 return <AlertWorkspace owner={owner} verifying={verifying} api={api} editable={scope.origin==='OFFLINE_FIXTURE'}/>;
}
export interface AlertSettings extends PreferenceInput { configured:boolean;baseline_sequence:number|null }
type PageDirection='older'|'newer';
export interface DecisionPage { items:Decision[];snapshot_sequence:number;next_sequence?:number|null;snapshot_expires_at?:string;next_cursor?:string|null;previous_cursor?:string|null }
export type AlertAPI<P extends AlertSettings,D extends DecisionPage> = {
 preferences:(signal:AbortSignal)=>Promise<P>;
 save:(input:PreferenceInput,signal:AbortSignal)=>Promise<Receipt>;
} & ({pagination?:'sequence';decisions:(through:number|undefined,after:number,signal:AbortSignal)=>Promise<D>;merge:(first:D,next:D)=>D}
 | {pagination:'cursor';decisions:(cursor:string|undefined,signal:AbortSignal)=>Promise<D>;replace:(first:D,next:D,direction:PageDirection)=>D});
/** Same form/state machine for the offline preview and the separate private native entry. */
export function AlertWorkspace<P extends AlertSettings,D extends DecisionPage>({owner,verifying,api,editable,native=false,onSaved}:{owner:string;verifying:boolean;api:AlertAPI<P,D>;editable:boolean;native?:boolean;onSaved?:()=>void}) {
 const {rejectRead}=useAuth();
 const [prefs,setPrefs]=useState<P|null>(null),[decisions,setDecisions]=useState<D|null>(null);
 const [target,setTarget]=useState(''),[enabled,setEnabled]=useState(false),[restock,setRestock]=useState(false);
 const [loading,setLoading]=useState(true),[error,setError]=useState<AuthError|null>(null),[attempt,setAttempt]=useState(0);
 const [saving,setSaving]=useState(false),[saveError,setSaveError]=useState<AuthError|null>(null),[notice,setNotice]=useState(''),[revision,setRevision]=useState('');
 const [needsReload,setNeedsReload]=useState(false),[more,setMore]=useState(false),[decisionError,setDecisionError]=useState<AuthError|null>(null),[now,setNow]=useState(Date.now);
 const [confirmClear,setConfirmClear]=useState(false);
 const [decisionDirection,setDecisionDirection]=useState<PageDirection|'latest'>('latest');
 const saveController=useRef<AbortController|null>(null),pageController=useRef<AbortController|null>(null);
 const retryAt=retryDeadline([error,saveError,decisionError]);
 useEffect(()=>{setNow(Date.now());if(retryAt<=Date.now())return;const timer=window.setInterval(()=>setNow(Date.now()),1000);return()=>clearInterval(timer);},[retryAt]);
 useEffect(()=>{
  if(verifying || !loading)return;
  const controller=new AbortController();
  void Promise.all([api.preferences(controller.signal),api.pagination==='cursor'?api.decisions(undefined,controller.signal):api.decisions(undefined,0,controller.signal)])
   .then(([settings,page])=>{if(controller.signal.aborted)return;setPrefs(settings);setDecisions(page);setTarget(settings.target_price?.amount??'');setEnabled(settings.target_price!==null);setRestock(settings.restock_enabled);setNeedsReload(false);setSaveError(null);setError(null);setLoading(false);})
   .catch(e=>{if(!controller.signal.aborted){const problem=failure(e);rejectRead(owner,problem);setError(problem);setLoading(false);}});
  return()=>controller.abort();
 },[api,owner,rejectRead,attempt,loading,verifying]);
 useEffect(()=>{
  pageController.current=new AbortController();setMore(false);
  if(verifying && saveController.current){saveController.current.abort();saveController.current=null;setSaving(false);setNeedsReload(true);setSaveError(new AuthError('uncertain','Session verification interrupted confirmation. Reload preferences before another save.'));}
  return()=>{pageController.current?.abort();saveController.current?.abort();};
 },[verifying]);
 async function save(event:FormEvent){
  event.preventDefault();
  let input;
  try{input=targetInput(enabled,target,restock);}catch{setSaveError(new AuthError('validation','Enter an INR amount from 0 to 1,000,000,000,000, with at most six decimal places. Use digits and a decimal point only.'));return;}
  await persist(input);
 }
 async function persist(input:PreferenceInput){
  if(verifying||saveController.current||saving||needsReload||retryAt>Date.now()||!editable)return;
  const controller=new AbortController();saveController.current=controller;setSaving(true);setSaveError(null);setNotice('');
  try{
   const receipt=await api.save(input,controller.signal);
   if(controller.signal.aborted)return;
   setPrefs(previous=>previous?{...previous,configured:true,target_price:receipt.target_price,restock_enabled:receipt.restock_enabled,baseline_sequence:receipt.baseline_sequence}:previous);
   setTarget(receipt.target_price?.amount??'');setEnabled(receipt.target_price!==null);setRestock(receipt.restock_enabled);setConfirmClear(false);onSaved?.();
   setRevision(receipt.revision);setNotice('Preferences saved for this context. No notification was sent.');
  }catch(e){if(!controller.signal.aborted){const problem=failure(e);rejectRead(owner,problem);setSaveError(problem);setNeedsReload(problem.kind!=='validation'&&problem.kind!=='rate-limited');}}
  finally{if(!controller.signal.aborted){setSaving(false);saveController.current=null;}}
 }
 async function moreDecisions(){
  if(api.pagination==='cursor'||!decisions||decisions.next_sequence==null||more||retryAt>Date.now())return;
  const controller=pageController.current!;setMore(true);setDecisionError(null);
  try{const next=await api.decisions(decisions.snapshot_sequence,decisions.next_sequence,controller.signal);const merged=api.merge(decisions,next);if(!controller.signal.aborted)setDecisions(merged);}
  catch(e){if(!controller.signal.aborted){const problem=failure(e);rejectRead(owner,problem);setDecisionError(problem);}}
  finally{if(!controller.signal.aborted)setMore(false);}
 }
 async function browseDecisions(direction:PageDirection|'latest'){
  if(api.pagination!=='cursor'||!decisions||more||verifying||retryAt>Date.now())return;
  const cursor=direction==='older'?decisions.next_cursor:direction==='newer'?decisions.previous_cursor:undefined;
  if(cursor===null)return;
  pageController.current?.abort();const controller=new AbortController();pageController.current=controller;setMore(true);setDecisionError(null);setDecisionDirection(direction);
  try{
   if(direction!=='latest'&&(!decisions.snapshot_expires_at||Date.parse(decisions.snapshot_expires_at)<=Date.now()))throw new AuthError('validation','This browsing snapshot has expired. Reload the latest decisions to continue.');
   const next=await api.decisions(cursor,controller.signal),replacement=direction==='latest'?next:api.replace(decisions,next,direction);
   if(!controller.signal.aborted)setDecisions(replacement);
  }catch(e){if(!controller.signal.aborted){const problem=failure(e);rejectRead(owner,problem);setDecisionError(problem);}}
  finally{if(!controller.signal.aborted)setMore(false);}
 }
 const reload=()=>{if(saveController.current)return;pageController.current?.abort();pageController.current=new AbortController();setMore(false);setLoading(true);setNotice('');setRevision('');setDecisionError(null);setAttempt(n=>n+1);};
 if(verifying)return null;
 return <section className="tracking-alerts" aria-label={native?'Private alert workspace':'Offline alert workspace'}>
  <div className="panel alert-settings"><header><Target size={20} aria-hidden/><div><h2>Alert preferences</h2><p>One target. One comparison context.</p></div></header>
   <p className="alert-boundary">{native?'Private saved-receipt rules. Monitoring is paused; email and Telegram delivery are off.':'Local, non-live configuration. These settings do not start monitoring or send notifications.'}</p>
   {loading?<p role="status" aria-busy="true">Loading saved preferences and decisions…</p>:error?<div role="alert"><p>{error.message}</p><button className="button button-secondary" disabled={retryAt>now} onClick={reload}>Reload alert data</button></div>:prefs&&<>
    <div className="alert-saved"><span>Saved target <strong>{prefs.target_price?formatINR(prefs.target_price):'Disabled'}</strong></span><span>Restock <strong>{prefs.restock_enabled?(native?'Enabled · awaiting future evidence':'Enabled for offline evaluation'):'Disabled'}</strong></span></div>
    {editable?<form onSubmit={e=>void save(e)}>
     <fieldset disabled={saving||needsReload}><legend className="sr-only">Context alert settings</legend>
      <label className="alert-toggle"><span><strong>Target-price eligibility</strong><small>{native?'Requires future adjacent comparable saved INR prices crossing your target.':'A future comparable crossing can qualify in offline evaluation.'}</small></span><input type="checkbox" checked={enabled} onChange={e=>{setEnabled(e.target.checked);setNotice('');}} aria-label="Enable target-price eligibility"/></label>
      <label htmlFor="alert-target">Target price (INR)</label><div className="alert-money"><span aria-hidden>₹</span><input id="alert-target" type="text" inputMode="decimal" maxLength={20} autoComplete="off" spellCheck={false} disabled={!enabled} value={target} onChange={e=>{setTarget(e.target.value);setNotice('');}} aria-describedby="alert-target-help" aria-invalid={saveError?.kind==='validation'}/></div>
      <p id="alert-target-help">Exact INR amount, up to six decimal places. Disable the target to clear it.</p>
      <label className="alert-toggle"><span><strong>Restock eligibility</strong><small>Requires adjacent confirmed unavailable → available evidence.</small></span><input type="checkbox" checked={restock} onChange={e=>{setRestock(e.target.checked);setNotice('');}} aria-label="Enable restock eligibility"/></label>
     </fieldset>
     <div className="alert-actions"><button className="button button-primary" disabled={saving||needsReload||retryAt>now} type="submit">{saving?'Saving preferences…':'Save preferences'}</button><button className="button button-secondary" disabled={saving||retryAt>now} type="button" onClick={reload}><RefreshCw size={15} aria-hidden/>Reload saved settings</button></div>
     {native&&<button className="text-link alert-remove" type="button" disabled={saving||needsReload||retryAt>now||!prefs.target_price&&!prefs.restock_enabled} onClick={()=>setConfirmClear(true)}>Remove alerts for this context</button>}
    </form>:<p className="alert-boundary">Unverified evidence is read-only here. Select the synthetic offline cohort to configure offline eligibility.</p>}
    {notice&&<p className="alert-success" role="status"><Check size={16} aria-hidden/>{notice}</p>}
    {saveError&&<div role="alert"><p>{saveError.message}</p>{needsReload&&<p>Reloading replaces your unsaved draft with the stored settings. No automatic save retry is made.</p>}</div>}
    {retryAt>now&&<p role="status">Wait {Math.ceil((retryAt-now)/1000)}s before trying again.</p>}
    <p className="alert-baseline">Effective after observation #{prefs.baseline_sequence??'—'}. Changes start a new comparison baseline; prior observations are not replayed. Concurrent edits use the last serialized save.</p>
    {revision&&<details className="alert-revision"><summary>Saved revision</summary><code>{revision}</code></details>}
   </>}
  </div>
  <div className="panel alert-decisions"><header><Bell size={20} aria-hidden/><div><h2>{native?'Private alert history':'Offline decisions'}</h2><p>Eligibility evidence, not delivered notifications.</p></div></header>
   <p className="alert-boundary">{native?'Saved native-receipt decisions only. No messages were sent. Historical checks are never replayed when settings change.':'Synthetic fixture outcomes only. Not real Amazon alerts. Nothing in this list was sent.'}</p>
   {!loading&&!error&&decisions&&<>
    {decisions.items.length?<ol className="alert-decision-list">{decisions.items.map(d=><li key={d.id}><div className="alert-outcome"><strong className={'alert-kind alert-kind-'+d.kind.toLowerCase()}>{outcome[d.kind].title}</strong><span>Observation #{d.triggering_sequence}{native?' · Not sent':''}</span></div><p>{outcome[d.kind].description}</p><div className="alert-decision-meta"><time dateTime={d.created_at}>{fullTime(d.created_at)}</time>{d.target_price&&<span>Target {formatINR(d.target_price)}</span>}</div></li>)}</ol>:<div className="alert-no-decisions"><h3>{native?'No alert decisions recorded':'No offline decisions recorded'}</h3><p>{!editable?'Unverified observations cannot produce offline alert decisions.':'There are no saved eligibility decisions for this context. Saving preferences does not evaluate old observations.'}</p></div>}
    {api.pagination==='cursor'?<nav className="alert-actions native-page-navigation" aria-label="Private decision pages" aria-busy={more}>
     <div role="status" aria-live="polite"><strong>{more?'Loading decisions…':`${decisions.items.length} loaded · snapshot #${decisions.snapshot_sequence}`}</strong>{decisions.items.length>0&&<span>Observations #{decisions.items[0].triggering_sequence}–#{decisions.items.at(-1)!.triggering_sequence}</span>}<small>One page · up to 100 decisions. Latest refreshes decisions and keeps your preference draft.</small></div>
     <div className="native-page-buttons"><button className="button button-secondary" disabled={more||retryAt>now||!decisions.next_cursor||decisionError?.kind==='validation'} onClick={()=>void browseDecisions('older')}>Older</button><button className="button button-secondary" disabled={more||retryAt>now||!decisions.previous_cursor||decisionError?.kind==='validation'} onClick={()=>void browseDecisions('newer')}>Newer</button><button className="button button-secondary" disabled={more||retryAt>now} onClick={()=>void browseDecisions('latest')}>Latest</button></div>
    </nav>:<div className="alert-actions"><span>{decisions.items.length} loaded · snapshot #{decisions.snapshot_sequence}</span>{decisions.next_sequence!=null&&<button className="button button-secondary" disabled={more||retryAt>now||decisions.items.length>=500} onClick={()=>void moreDecisions()}>{more?'Loading decisions…':'Load more decisions'}</button>}</div>}
    {decisionError&&<div role="alert"><p>{decisionError.message}{api.pagination!=='cursor'&&' Use Load more decisions to retry deliberately.'}</p>{api.pagination==='cursor'&&decisionError.kind!=='validation'&&<button className="text-link" disabled={more||retryAt>now} onClick={()=>void browseDecisions(decisionDirection)}>Retry decisions page</button>}</div>}
   </>}
  </div>
  {native&&<Dialog open={confirmClear} title="Remove alerts for this context" dismissible={!saving} onClose={()=>{if(!saving)setConfirmClear(false);}}><p>Disable the saved target and restock rule? Existing decisions remain in your private history. Monitoring stays paused.</p><div className="alert-actions"><button className="button button-secondary" disabled={saving} onClick={()=>setConfirmClear(false)}>Keep alerts</button><button className="button button-primary" disabled={saving||needsReload||retryAt>now} onClick={()=>void persist({target_price:null,restock_enabled:false})}>{saving?'Removing…':'Remove alerts'}</button></div>{saveError&&<p role="alert">{saveError.message}</p>}</Dialog>}
 </section>;
}
