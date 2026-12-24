import { useEffect,useRef,useState,type FormEvent } from 'react';
import { useAuth } from '../app/auth';
import { Dialog } from '../components/ui';
import { AuthError } from '../lib/browser-auth';
import { fullTime } from '../lib/model';
import { createPrivateClairClient } from './client';
import { channelReasonLabels,deliveryStateLabels,type DeliveryData,type DeliveryItem,type DeliveryPreferenceInput } from './delivery-contracts';

const client=createPrivateClairClient();
type Resource={status:'loading'}|{status:'error';error:AuthError}|{status:'ready';data:DeliveryData};
function problem(error:unknown){return error instanceof AuthError?error:new AuthError('invalid-response','Offline delivery evidence could not be validated. Reload deliberately.');}

export function DeliveryPanel({verifying}:{verifying:boolean}){
 const owner=useAuth().account!.id;
 return <OwnerDeliveryPanel key={owner} verifying={verifying}/>;
}
function OwnerDeliveryPanel({verifying}:{verifying:boolean}){
 const auth=useAuth(),owner=auth.account!.id,[resource,setResource]=useState<Resource>({status:'loading'}),[revision,setRevision]=useState(0);
 useEffect(()=>{
  const controller=new AbortController();
  void client.delivery(controller.signal).then(data=>{if(!controller.signal.aborted)setResource({status:'ready',data});}).catch((error:unknown)=>{
   if(controller.signal.aborted)return;const issue=problem(error);auth.rejectRead(owner,issue);setResource({status:'error',error:issue});
  });
  return()=>controller.abort();
 },[owner,revision,auth.rejectRead]);
 function reload(){setResource({status:'loading'});setRevision(value=>value+1);}
 return <section className="panel monitor-card delivery-panel" aria-label="Tracking delivery controls">
  <h2>Tracking delivery controls</h2>
  <div className="delivery-lock"><strong>Real delivery locked</strong><p>Email and Telegram are offline only. External delivery is disabled and real delivery is not authorized. Fake transport acceptance never means a message was sent.</p></div>
  {resource.status==='loading'?<p role="status">Reading offline delivery controls…</p>:resource.status==='error'?<div role="alert"><p>{resource.error.message}</p><button className="button button-secondary" disabled={verifying} onClick={reload}>Reload delivery controls</button></div>:
   <DeliveryControls key={JSON.stringify(resource.data)} data={resource.data} verifying={verifying} reload={reload}/>}
 </section>;
}

function DeliveryControls({data,verifying,reload}:{data:DeliveryData;verifying:boolean;reload:()=>void}){
 const auth=useAuth(),owner=auth.account!.id;
 const [draft,setDraft]=useState<DeliveryPreferenceInput>({email_enabled:data.preferences.email_enabled,telegram_enabled:data.preferences.telegram_enabled});
 const [cancel,setCancel]=useState<DeliveryItem|null>(null),[busy,setBusy]=useState(false),[needsReload,setNeedsReload]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
 const pending=useRef<AbortController|null>(null);
 useEffect(()=>()=>pending.current?.abort(),[]);
 useEffect(()=>{
  if(!verifying)return;
  setCancel(null);
  if(pending.current){pending.current.abort();pending.current=null;setBusy(false);setNeedsReload(true);setError('Session verification interrupted the action. Reload delivery controls before another change.');}
 },[verifying]);
 const disabled=busy||verifying||needsReload;
 async function write(action:'preferences'|'cancel'){
  if(disabled||action==='cancel'&&!cancel)return;
  const controller=new AbortController();pending.current=controller;setBusy(true);setError('');setNotice('');
  try{
   if(action==='preferences'){
    await client.saveDeliveryPreferences(draft,controller.signal);
    if(!controller.signal.aborted){setNotice('Tracking consent saved. Recipient verification, separate authorization and real delivery remain required. Reload to inspect current gates.');setNeedsReload(true);}
   }else{
    const result=await client.cancelDelivery(data,cancel!.id,controller.signal);
    if(!controller.signal.aborted){setNotice(deliveryStateLabels[result.state]+'. Reload current history before another action.');setNeedsReload(true);setCancel(null);}
   }
  }catch(issue){if(!controller.signal.aborted){const err=problem(issue);auth.rejectRead(owner,err);setError(err.message);setNeedsReload(true);}}
  finally{if(pending.current===controller)pending.current=null;if(!controller.signal.aborted)setBusy(false);}
 }
 function save(event:FormEvent){event.preventDefault();if(disabled)return;if(draft.email_enabled===data.preferences.email_enabled&&draft.telegram_enabled===data.preferences.telegram_enabled){setNotice('No tracking consent changes to save.');setError('');return;}void write('preferences');}
 return <>
  <form className="monitor-form delivery-consent" onSubmit={save}>
   <p className="monitor-note">These tracking channel flags are separate from account Email and Telegram preferences. Saving them records your explicit choice; it does not verify a recipient, grant operator authorization or send messages.</p>
   {(['EMAIL','TELEGRAM'] as const).map(name=>{
    const channel=data.channels[name],label=name==='EMAIL'?'Email':'Telegram',field=name==='EMAIL'?'email_enabled':'telegram_enabled';
    return <div className="tracking-delivery-channel" key={name}>
     <label className="monitor-check"><input type="checkbox" aria-label={label+' tracking consent'} checked={draft[field]} disabled={disabled} onChange={event=>setDraft({...draft,[field]:event.target.checked})}/><span>{label} tracking consent<small>Explicit choice for this tracking channel</small></span></label>
     <p className="delivery-reason">{channelReasonLabels[channel.reason]}</p>
     <dl className="delivery-proofs">
      <div><dt>Recipient verification</dt><dd>{channel.recipient_verified?'Test-only proof recorded':'Recipient verification required'}</dd></div>
      <div><dt>Recipient owner consent</dt><dd>{channel.recipient_consented?'Test-only consent recorded':'Owner consent required'}</dd></div>
      <div><dt>Operator authorization</dt><dd>{channel.authorization_present?'Isolated test authorization only':'Operator authorization required'}</dd></div>
      <div><dt>Proof source</dt><dd>{channel.provenance==='TEST_ONLY'?'Isolated test evidence · No real permission':'No proof recorded'}</dd></div>
     </dl>
    </div>;
   })}
   <div className="monitor-actions"><button className="button button-primary" type="submit" disabled={disabled}>{busy?'Recording offline action…':'Save tracking consent'}</button><button className="button button-secondary" type="button" disabled={busy||verifying} onClick={reload}>Reload delivery controls</button></div>
  </form>
  {notice&&<p className="delivery-message" role="status">{notice}</p>}{error&&<p className="delivery-message" role="alert">{error}</p>}
  <div className="delivery-history">
   <h3>Recent offline delivery work</h3><p className="monitor-note">Up to 20 recent offline records, separate from internal mock history and native receipt eligibility.{data.has_more?' Older records are outside this bounded view.':''}</p>
   {data.items.length===0?<div className="monitor-empty"><h3>No offline delivery records</h3><p>No messages were sent. Saving tracking consent does not create a job or establish recipient proof.</p></div>:<ol className="delivery-records">{data.items.map(item=><li key={item.id}>
    <div className="delivery-record-title"><strong>{item.kind==='RESTOCK'?'Restock':'Target price'} · {item.channel==='EMAIL'?'Email':'Telegram'}</strong><span>{item.origin==='MOCK'?'Mock history':'Offline fixture'}</span></div>
    <p className="delivery-state">{deliveryStateLabels[item.state]}</p>
    <p className="delivery-product">{item.origin==='MOCK'?'Mock product · No Amazon PIN context':<>{item.product.asin} · {item.product.provider==='clair'?'Clair · PIN '+item.product.pin:'ASA · GENERAL · Location unverified'}</>}</p>
    <dl className="delivery-row-details"><div><dt>Recorded price</dt><dd>{item.price?<span>INR {item.price.amount}</span>:'Price not recorded'}</dd></div><div><dt>Completed check</dt><dd>{item.check_completed_at?<time dateTime={item.check_completed_at}>{fullTime(item.check_completed_at)}</time>:'Check time not recorded'}</dd></div><div><dt>Created</dt><dd><time dateTime={item.created_at}>{fullTime(item.created_at)}</time></dd></div><div><dt>Available for offline work</dt><dd><time dateTime={item.available_at}>{fullTime(item.available_at)}</time></dd></div><div><dt>Offline attempts</dt><dd>{item.attempt_count} / {item.channel==='EMAIL'?3:1}</dd></div><div><dt>Terminal reason</dt><dd>{item.terminal_reason===null?'Not recorded':item.terminal_reason.toLowerCase().replaceAll('_',' ')}</dd></div></dl>
    {item.can_cancel&&<button className="button button-secondary" disabled={disabled} onClick={()=>{setError('');setCancel(item);}}>Cancel offline work</button>}
   </li>)}</ol>}
  </div>
  <Dialog title="Cancel offline delivery work" open={cancel!==null&&!verifying} dismissible={!busy} onClose={()=>{if(!busy)setCancel(null);}}>
   <p>Cancel this {cancel?.channel==='EMAIL'?'Email':'Telegram'} offline record? This stops eligible future local work. A request already accepted by a fake transport cannot be recalled. No real message is sent by this action.</p>
   <div className="monitor-actions"><button className="button button-secondary" disabled={busy} onClick={()=>setCancel(null)}>Keep offline work</button><button className="button button-primary" disabled={disabled} onClick={()=>void write('cancel')}>{busy?'Canceling…':'Confirm cancellation'}</button></div>{error&&<p role="alert">{error}</p>}
  </Dialog>
 </>;
}
