import { useCallback,useEffect,useRef,useState,type FormEvent } from 'react';
import { Bell,Clock3,ShieldCheck,RefreshCw } from 'lucide-react';
import { useAuth } from '../app/auth';
import { AuthError } from '../lib/browser-auth';
import { fullTime } from '../lib/model';
import { isClairEntry,type ManagedEntry } from '../lib/watchlist';
import { createPrivateClairClient,ownedReadiness } from './client';
import { intervalValue,preferenceChanges,reasonLabels,scenarios,type OwnerSettings,type SettingsChanges,type MonitoringData,type Scenario,type SimulationData } from './monitoring-contracts';
import './monitoring.css';
import { RecurringPanel } from './RecurringPanel';
import { DeliveryPanel } from './DeliveryPanel';

const client=createPrivateClairClient();
type Resource<T>={status:'loading'}|{status:'error';error:AuthError}|{status:'ready';data:T};
function problem(e:unknown){return e instanceof AuthError?e:new AuthError('invalid-response','The response could not be validated. Reload deliberately; no replacement data was used.');}
function useResource<T>(load:(signal:AbortSignal)=>Promise<T>){
 const auth=useAuth(),owner=auth.account!.id,[state,setState]=useState<Resource<T>>({status:'loading'}),[revision,setRevision]=useState(0);
 useEffect(()=>{const c=new AbortController();void load(c.signal).then(data=>{if(!c.signal.aborted)setState({status:'ready',data});}).catch((e:unknown)=>{if(c.signal.aborted)return;const error=problem(e);setState({status:'error',error});auth.rejectRead(owner,error);});return()=>c.abort();},[load,owner,revision,auth.rejectRead]);
 return {state,reload:()=>{setState({status:'loading'});setRevision(n=>n+1);}};
}
function Failure({error,reload}:{error:AuthError;reload:()=>void}){return <div role="alert" className="monitor-error"><p>{error.message}</p><button className="button button-secondary" onClick={reload}>Reload saved state</button></div>;}
const settingsLoad=(signal:AbortSignal)=>client.settings(signal);
function AccountPreferences({verifying}:{verifying:boolean}){
 const {state,reload}=useResource(settingsLoad);
 return <section className="panel monitor-card"><div className="monitor-section-title"><ShieldCheck aria-hidden size={21}/><h2>Request & channel preferences</h2></div><p className="muted">These account preferences describe what you want. They never grant provider execution, owner consent or permission to spend.</p>
 {state.status==='loading'?<p role="status">Reading account preferences…</p>:state.status==='error'?<Failure error={state.error} reload={reload}/>:<PreferencesForm key={JSON.stringify(state.data)} saved={state.data} verifying={verifying} reload={reload}/>}</section>;
}
function PreferencesForm({saved,verifying,reload}:{saved:OwnerSettings;verifying:boolean;reload:()=>void}){
 const auth=useAuth(),owner=auth.account!.id,[draft,setDraft]=useState(saved),[interval,setInterval]=useState(String(saved.default_check_interval_seconds));
 const [busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[needsReload,setNeedsReload]=useState(false);
 const pending=useRef<AbortController|null>(null);
 useEffect(()=>()=>pending.current?.abort(),[]);
 useEffect(()=>{if(verifying&&pending.current){pending.current.abort();setBusy(false);setNeedsReload(true);setError('Session verification interrupted the save. Reload saved state before another attempt.');}},[verifying]);
 async function save(e:FormEvent){
  e.preventDefault();if(busy||verifying||needsReload)return;
  let changes:SettingsChanges;try{changes=preferenceChanges(saved,draft,interval);}catch{setError('Use a whole number of seconds from 60 to 2,147,483,647 for a changed interval.');return;}
  if(!Object.keys(changes).length){setError('');setNotice('No preference changes to save.');return;}
  const c=new AbortController();pending.current=c;setBusy(true);setError('');setNotice('');
  try{await client.saveSettings(changes,c.signal);if(!c.signal.aborted){setNotice('Preferences saved. Monitoring and external delivery remain disabled.');setNeedsReload(true);}}
  catch(e){if(!c.signal.aborted){const err=problem(e);auth.rejectRead(owner,err);setError(err.message);setNeedsReload(true);}}
  finally{if(pending.current===c)pending.current=null;if(!c.signal.aborted)setBusy(false);}
 }
 const disabled=busy||verifying||needsReload;
 return <form onSubmit={e=>void save(e)} className="monitor-form">
 <label className="monitor-check"><input type="checkbox" checked={!draft.paused} disabled={disabled} onChange={e=>setDraft({...draft,paused:!e.target.checked})}/><span>Allow future monitoring requests<small>Account preference only. Existing subscriptions stay PAUSED; separate authorization and consent are required.</small></span></label>
 <label>Default desired interval (seconds)<input inputMode="numeric" value={interval} disabled={disabled} onChange={e=>setInterval(e.target.value)} aria-describedby="default-interval-note"/><small id="default-interval-note">Applies to new subscriptions only. Minimum 60 seconds; Free budgets may require much longer intervals.</small></label>
 <div className="monitor-options"><label className="monitor-check"><input type="checkbox" checked={draft.notifications_enabled} disabled={disabled} onChange={e=>setDraft({...draft,notifications_enabled:e.target.checked})}/><span>Allow notification eligibility</span></label><label className="monitor-check"><input type="checkbox" checked={draft.email_enabled} disabled={disabled} onChange={e=>setDraft({...draft,email_enabled:e.target.checked})}/><span>Email preference</span></label><label className="monitor-check"><input type="checkbox" checked={draft.telegram_enabled} disabled={disabled} onChange={e=>setDraft({...draft,telegram_enabled:e.target.checked})}/><span>Telegram preference</span></label></div>
 <p className="monitor-note">Channels are not connected for real delivery. Notification mode: {saved.notification_mode==='CHANGE_ONLY'?'changes only':'legacy every-check preference (not supported for new work)'}.</p>
 {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
 <div className="monitor-actions"><button className="button button-primary" disabled={disabled} type="submit">{busy?'Saving preferences…':'Save account preferences'}</button><button className="button button-secondary" disabled={busy||verifying} type="button" onClick={reload}>Reload account preferences</button></div>
 </form>;
}
function ProductReadiness({entry,verifying}:{entry:ManagedEntry;verifying:boolean}){
 const load=useCallback((signal:AbortSignal)=>ownedReadiness(client,entry,signal),[entry]);
 const {state,reload}=useResource(load);
 return <>{state.status==='loading'?<p role="status">Reading monitoring gates…</p>:state.status==='error'?<Failure error={state.error} reload={reload}/>:<ReadinessDetails key={JSON.stringify(state.data)} data={state.data} verifying={verifying} reload={reload}/>}</>;
}
function ReadinessDetails({data,verifying,reload}:{data:MonitoringData;verifying:boolean;reload:()=>void}){
 const auth=useAuth(),owner=auth.account!.id,[interval,setInterval]=useState(String(data.interval_seconds)),[busy,setBusy]=useState(false),[message,setMessage]=useState(''),[failed,setFailed]=useState(false),[needsReload,setNeedsReload]=useState(false);
 const pending=useRef<AbortController|null>(null);
 useEffect(()=>()=>pending.current?.abort(),[]);
 useEffect(()=>{if(verifying&&pending.current){pending.current.abort();setBusy(false);setNeedsReload(true);setFailed(true);setMessage('Session verification interrupted the save. Reload before another attempt.');}},[verifying]);
 async function save(e:FormEvent){e.preventDefault();if(busy||verifying||needsReload)return;let seconds:number;try{seconds=intervalValue(interval);}catch{setFailed(true);setMessage('Use whole seconds from 60 to 2,147,483,647.');return;}
 const c=new AbortController();pending.current=c;setBusy(true);setMessage('');
 try{await client.saveFrequency(data,seconds,c.signal);if(!c.signal.aborted){setFailed(false);setMessage('Desired frequency saved. PAUSED status and the saved due marker are unchanged.');setNeedsReload(true);}}
 catch(e){if(!c.signal.aborted){const err=problem(e);auth.rejectRead(owner,err);setFailed(true);setMessage(err.message);setNeedsReload(true);}}
 finally{if(pending.current===c)pending.current=null;if(!c.signal.aborted)setBusy(false);}}
 return <div className="monitor-readiness"><div className="monitor-badges"><span className="neutral-chip">{data.subscription_status==='PAUSED'?'Monitoring Paused':'Execution disabled'}</span><span className="neutral-chip">Authorization Required</span>{data.budget_status==='BLOCKED'&&<span className="neutral-chip">Budget Blocked</span>}{data.provider_error&&<span className="neutral-chip">Provider Error</span>}</div>
 <dl className="monitor-metrics"><div><dt>Provider / delivery</dt><dd>{data.provider==='clair'?'Clair · PIN '+data.pin:'ASA · GENERAL (location unverified)'}</dd></div><div><dt>Next Eligible Check</dt><dd>Not scheduled<small>Recurring execution is disabled; every gate must be satisfied.</small></dd></div><div><dt>Last successful check</dt><dd>{data.last_successful_at?<time dateTime={data.last_successful_at}>{fullTime(data.last_successful_at)}</time>:'No verified saved check'}</dd></div><div><dt>Last attempted check</dt><dd>{data.last_attempt_at?<time dateTime={data.last_attempt_at}>{fullTime(data.last_attempt_at)}</time>:'Not recorded'}</dd></div></dl>
 <ul className="monitor-reasons" aria-label="Execution blockers">{data.reasons.map(reason=><li key={reason}>{reasonLabels[reason]}</li>)}</ul>
 <form onSubmit={e=>void save(e)} className="monitor-frequency"><label>Desired check interval (seconds)<input inputMode="numeric" value={interval} disabled={!data.interval_editable||busy||verifying||needsReload} onChange={e=>setInterval(e.target.value)}/></label><button className="button button-secondary" disabled={!data.interval_editable||busy||verifying||needsReload} type="submit">{busy?'Saving frequency…':'Save desired frequency'}</button></form>
 <p className="monitor-note">Saving a frequency does not start a timer, fund requests or change PAUSED status. ASA settings remain blocked pending billing review.</p>
 {message&&<p role={failed?'alert':'status'}>{message}</p>}<p className="monitor-note">Readiness snapshot: {fullTime(data.observed_at)}. Reload after changing account preferences.</p>
 <details><summary>Saved scheduling marker</summary><p>{fullTime(data.saved_due_at)} is a stored marker, not a promise of execution.</p><p>Account requests {data.account_requests_allowed?'allowed by preference':'paused'}. {data.settings_configured?'A saved settings row exists.':'Default policy applies; it is not standing owner consent.'}</p></details>
 <button className="text-link" disabled={busy||verifying} onClick={reload}><RefreshCw size={14} aria-hidden/>Reload monitoring status</button>
 </div>;
}
const notificationLoad=async(signal:AbortSignal)=>{const [items,telegram]=await Promise.all([client.notifications(signal),client.telegramStatus(signal)]);return {items,telegram};};
function NotificationHistory(){
 const {state,reload}=useResource(notificationLoad);
 return <section className="panel monitor-card"><div className="monitor-section-title"><Bell aria-hidden size={21}/><h2>Notifications Not Sent</h2></div><p className="muted">Recent internal simulated work is separate from private Clair alert eligibility. No email or Telegram delivery is active.</p>
 {state.status==='loading'?<p role="status">Reading internal history…</p>:state.status==='error'?<Failure error={state.error} reload={reload}/>:<><div className="monitor-notice">Telegram binding: {state.data.telegram.binding==='NONE'?'Not linked':'Test-only binding'} · Challenge {state.data.telegram.challenge_state.toLowerCase()}. External delivery disabled.</div>
 {state.data.items.length===0?<div className="monitor-empty"><h3>No internal notification records</h3><p>Your saved Clair observations and eligibility decisions do not become sent messages. View native decisions from the product history.</p></div>:<ul className="monitor-notifications">{state.data.items.map(item=><li key={item.id}><strong>Simulated restock · {item.state==='PENDING'?'Pending, not sent':'Canceled, not sent'}</strong><time dateTime={item.created_at}>{fullTime(item.created_at)}</time><small>Internal record {item.id} · {item.eligible_now?'Currently eligible for internal work':'Not currently eligible'}</small></li>)}</ul>}
 <p className="monitor-note">Up to 20 recent INTERNAL mock records. No unread count or delivered status is inferred.</p><button className="text-link" onClick={reload}>Reload notification history</button></>}
 </section>;
}
function DryRun(){
 const auth=useAuth(),owner=auth.account!.id,[scenario,setScenario]=useState<Scenario>('READY'),[data,setData]=useState<SimulationData|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const pending=useRef<AbortController|null>(null);useEffect(()=>()=>pending.current?.abort(),[]);
 async function run(){if(busy)return;const c=new AbortController();pending.current=c;setBusy(true);setData(null);setError('');try{const result=await client.simulate(scenario,c.signal);if(!c.signal.aborted)setData(result);}catch(e){if(!c.signal.aborted){const err=problem(e);auth.rejectRead(owner,err);setError(err.message);}}finally{if(!c.signal.aborted)setBusy(false);}}
 return <section className="panel monitor-card monitor-dry-run"><div className="monitor-section-title"><Clock3 aria-hidden size={21}/><h2>Fictional scheduling lab</h2></div><p className="muted">A fixed synthetic plan explains fairness, shared checks and refusal. It never uses your subscriptions, creates jobs or calls a provider.</p><div className="monitor-actions"><label>Fictional scenario<select aria-label="Fictional scenario" value={scenario} disabled={busy} onChange={e=>{setScenario(e.target.value as Scenario);setData(null);}}>{scenarios.map(s=><option key={s} value={s}>{s.toLowerCase().replaceAll('_',' ')}</option>)}</select></label><button className="button button-secondary" disabled={busy} onClick={()=>void run()}>{busy?'Planning…':'Run fictional dry run'}</button></div>
 {error&&<p role="alert">{error}</p>}{data&&<div aria-live="polite"><p className="monitor-notice">Fictional clock: {fullTime(data.clock)} · {data.planned_checks} hypothetical checks · ZERO requests or messages.</p><ol className="monitor-plan">{data.items.map(item=><li key={item.owner}><strong>{item.owner} · {item.product}</strong><span>{item.outcome.replaceAll('_',' ')} — {item.reason}</span>{item.next_candidate_at&&<small>Fictional next candidate: {fullTime(item.next_candidate_at)}</small>}</li>)}</ol><details><summary>Fictional email & Telegram previews</summary><p>Existing template renderers only. No real recipient, link, sender or dispatch.</p><h3>Email: {data.email_subject}</h3><pre>{data.email_body}</pre><h3>Telegram</h3><pre>{data.telegram_body}</pre></details></div>}
 </section>;
}
export function MonitoringWorkspace({entries,verifying}:{entries:ManagedEntry[];verifying:boolean}){
 const real=entries.filter(e=>!e.product.simulated&&e.product.namespace==='amazon-in'),[chosen,setChosen]=useState('');
 const selected=real.find(e=>e.subscription_id===chosen)??real[0];
 return <div className="monitor-workspace"><section className="monitor-hero"><span className="eyebrow">CONTROL CENTER</span><h1 tabIndex={-1}>Monitoring, on your terms.</h1><p>Save your preferences. Understand every gate. Nothing runs automatically.</p><span className="neutral-chip">No automatic checks or external delivery</span></section>
 <div className="monitor-layout"><div className="monitor-column"><section className="panel monitor-card"><h2>Product readiness</h2>{real.length?<><label>Product for monitoring settings<select value={selected.subscription_id} onChange={e=>setChosen(e.target.value)}>{real.map(e=><option key={e.subscription_id} value={e.subscription_id}>{e.label??e.product.product_id} · {e.product.context.delivery_region}</option>)}</select></label><ProductReadiness key={selected.subscription_id} entry={selected} verifying={verifying}/></>:<div className="monitor-empty"><h3>No owned Amazon products yet</h3><p>Add a dormant product from your watchlist. No sample product is substituted here.</p></div>}</section>{selected&&<RecurringPanel key={selected.subscription_id} entry={selected} verifying={verifying}/>}{selected&&isClairEntry(selected)&&<RecurringPanel key={"native:"+selected.subscription_id} entry={selected} verifying={verifying} native/>}<DryRun/></div><div className="monitor-column"><DeliveryPanel verifying={verifying}/><AccountPreferences verifying={verifying}/><NotificationHistory/></div></div>
 </div>;
}
