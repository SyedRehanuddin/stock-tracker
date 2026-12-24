import { useEffect,useRef,useState } from 'react';
import { useAuth } from '../app/auth';
import { Dialog } from '../components/ui';
import { AuthError } from '../lib/browser-auth';
import { fullTime } from '../lib/model';
import type { ManagedEntry } from '../lib/watchlist';
import { createPrivateClairClient,ownedLifecycle,ownedNativeLifecycle } from './client';
import { grantLabels,formatMicroUSD,type PlanLifecycle,type RecurringGrant } from './recurring-contracts';

const client=createPrivateClairClient();
type Resource={status:'loading'}|{status:'error';error:AuthError}|{status:'ready';data:PlanLifecycle};
export function RecurringPanel({entry,verifying,native=false}:{entry:ManagedEntry;verifying:boolean;native?:boolean}){
 const auth=useAuth(),owner=auth.account!.id,[resource,setResource]=useState<Resource>({status:'loading'}),[retry,setRetry]=useState(0);
 useEffect(()=>{const controller=new AbortController();
  void (native?ownedNativeLifecycle:ownedLifecycle)(client,entry,controller.signal).then(data=>{
   if(!controller.signal.aborted)setResource({status:'ready',data});
  }).catch((e:unknown)=>{if(controller.signal.aborted)return;const error=e instanceof AuthError?e:new AuthError('invalid-response','Offline plan data could not be validated.');auth.rejectRead(owner,error);setResource({status:'error',error});});
  return()=>controller.abort();
 },[entry,owner,retry,auth.rejectRead,native]);
 function reload(){setResource({status:'loading'});setRetry(n=>n+1);}
 return <section className="panel monitor-card" aria-label={native?"Finite native Clair plans":"Controlled offline recurring plans"}><span className="eyebrow">FINITE CONSENT</span><h2>{native?"Finite native Clair pilot":"Controlled offline monitoring"}</h2><p className="muted">A reviewed operator plan, owner consent and provider funding are three separate gates. These controls never start a worker or make a live request.</p>
 {resource.status==='loading'?<p role="status">{native?'Reading finite native plans…':'Reading finite offline plans…'}</p>:resource.status==='error'?<div role="alert"><p>{resource.error.message}</p><button className="button button-secondary" onClick={reload}>{native?"Reload native plans":"Reload offline plans"}</button></div>:<>
 {!resource.data.lifecycle_available?<p className="monitor-notice">{resource.data.reason==='ASA_BLOCKED'?'ASA remains blocked pending billing review. No recurring ASA consent is available.':'Offline recurring consent is restricted to the isolated test database. Real Clair monitoring stays PAUSED.'}</p>:resource.data.items.length===0?<div className="monitor-empty"><h3>{native?"No reviewed native pilot":"No reviewed offline plan"}</h3><p>{native?"Fresh Free funding and source-use review are required before an operator can create a finite plan. Historical receipts and single-request windows confer no recurring authority.":"An operator must supply a finite synthetic test plan first. Saved preferences cannot create funding, authorization or consent."}</p></div>:<div className="recurring-plan-list">{resource.data.items.map(plan=><GrantCard key={plan.id+JSON.stringify(plan)} plan={plan} data={resource.data} verifying={verifying} reload={reload}/>)}</div>}
 <p className="monitor-note">At most three checks per reviewed plan, with an expiry of at most ten minutes. Failure, uncertainty, cancellation or exhausted limits stop future cycles. No automatic retries, renewal or external notifications.</p><button className="text-link" disabled={verifying} onClick={reload}>{native?"Reload native plans":"Reload offline plans"}</button>
 </>}
 </section>;
}

function GrantCard({plan,data,verifying,reload}:{plan:RecurringGrant;data:PlanLifecycle;verifying:boolean;reload:()=>void}){
 const native=!data.offline_only;
 const auth=useAuth(),owner=auth.account!.id,[choice,setChoice]=useState<boolean|null>(null),[checked,setChecked]=useState(false),[busy,setBusy]=useState(false),[needsReload,setNeedsReload]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
 const pending=useRef<AbortController|null>(null);
 useEffect(()=>()=>pending.current?.abort(),[]);
 useEffect(()=>{if(verifying&&pending.current){pending.current.abort();setBusy(false);setNeedsReload(true);setError('Session verification interrupted consent. Reload the saved plan before another action.');}},[verifying]);
 async function save(){if(choice===null||busy||verifying||needsReload||choice&&!checked)return;
  const controller=new AbortController();pending.current=controller;setBusy(true);setError('');setNotice('');
  try{await (data.offline_only?client.recurringConsent(data,plan.id,choice,controller.signal):client.nativeRecurringConsent(data,plan.id,choice,controller.signal));if(!controller.signal.aborted){setNotice(choice?`${native?'Native pilot':'Offline'} consent recorded. No execution was performed. Reload for current state.`:`${native?'Native pilot':'Offline'} consent revoked. Historical evidence is retained; no refund or retry is performed.`);setNeedsReload(true);setChoice(null);}}
  catch(e){if(!controller.signal.aborted){const problem=e instanceof AuthError?e:new AuthError('uncertain','Consent could not be confirmed. Reload before another action.');auth.rejectRead(owner,problem);setError(problem.message);setNeedsReload(true);}}
  finally{if(pending.current===controller)pending.current=null;if(!controller.signal.aborted)setBusy(false);}
 }
 const disabled=verifying||busy||needsReload;
 return <article className="recurring-plan"><div className="monitor-badges"><span className="neutral-chip">{native?"NATIVE PILOT AUTHORITY":"OFFLINE FIXTURE"}</span><strong>{native&&plan.state==='READY'?'Ready for a separately authorized pilot step':native&&plan.state==='IN_FLIGHT'?'Native pilot attempt in progress':grantLabels[plan.state]}</strong></div><dl className="monitor-metrics"><div><dt>Finite checks</dt><dd>{plan.admitted_checks} / {plan.max_checks} admitted</dd></div><div><dt>{native?"Maximum approved Free usage":"Maximum synthetic debit"}</dt><dd>{formatMicroUSD(plan.max_debit_micro_usd)}<small>Reviewed cap, not account balance</small></dd></div><div><dt>Plan frequency</dt><dd>{plan.interval_seconds} seconds</dd></div><div><dt>Consent expiry</dt><dd><time dateTime={plan.expires_at}>{fullTime(plan.expires_at)}</time></dd></div></dl>
 {plan.next_candidate_at&&<p className="monitor-note">Next eligible candidate: {fullTime(plan.next_candidate_at)}. Eligibility is checked again with database time.</p>}
 {plan.consented_at&&<p className="monitor-note">Owner consent recorded {fullTime(plan.consented_at)}{plan.revoked_at?'; revoked '+fullTime(plan.revoked_at):''}.</p>}
 <div className="monitor-actions">{plan.state==='CONSENT_REQUIRED'&&<button className="button button-primary" disabled={disabled} onClick={()=>{setChecked(false);setChoice(true);}}>{native?"Review native consent":"Review offline consent"}</button>}{plan.state!=='REVOKED'&&<button className="button button-secondary" disabled={disabled} onClick={()=>setChoice(false)}>{native?"Revoke native plan":"Revoke offline plan"}</button>}{needsReload&&<button className="button button-secondary" disabled={busy||verifying} onClick={reload}>Reload saved plan</button>}</div>
 {notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}
 <Dialog title={choice?(native?'Consent to finite Clair checks':'Consent to finite offline checks'):(native?'Revoke this native plan':'Revoke this offline plan')} open={choice!==null&&!verifying} dismissible={!busy} onClose={()=>{if(!busy)setChoice(null);}}><p>{choice?`Authorize at most ${plan.max_checks} ${native?'provider':'synthetic'} checks for this exact Clair PIN context, within the displayed expiry and ${formatMicroUSD(plan.max_debit_micro_usd)} Free-usage cap? Consent alone does not dispatch a request or start a worker. Separate operator execution permission is required; no renewal or notifications are enabled.`:'Stop this finite plan and fence outstanding work? Original consent, attempts and conservative debit evidence remain. This action cannot recall a request already in progress.'}</p>
 {choice&&<label className="recurring-confirm"><input type="checkbox" checked={checked} disabled={disabled} onChange={e=>setChecked(e.target.checked)}/>{native?"I explicitly consent to this finite Clair pilot":"I explicitly consent to this finite OFFLINE plan"}</label>}
 <div className="monitor-actions"><button className="button button-secondary" disabled={busy} onClick={()=>setChoice(null)}>Keep current state</button><button className="button button-primary" disabled={disabled||choice===true&&!checked} onClick={()=>void save()}>{busy?'Recording…':choice?(native?'Confirm native consent':'Confirm offline consent'):'Confirm revocation'}</button></div>{error&&<p role="alert">{error}</p>}</Dialog>
 </article>;
}
