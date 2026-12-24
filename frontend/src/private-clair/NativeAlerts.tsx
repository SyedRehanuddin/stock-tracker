import { useEffect,useMemo,useState } from 'react';
import { AlertWorkspace } from '../components/TrackingAlerts';
import { useAuth } from '../app/auth';
import { AuthError } from '../lib/browser-auth';
import { formatINR } from '../lib/tracking';
import { type NativeSettings } from './alert-contracts';
import { replaceDecisionPage } from './history-pages';
import { createPrivateClairClient,type NativeContext } from './client';

const client=createPrivateClairClient();
export function NativeAlerts({subscription,scope,verifying,onSaved}:{subscription:string;scope:NativeContext;verifying:boolean;onSaved:()=>void}){
 const auth=useAuth(),{stream_id,asin,pin,baseline}=scope;
 const api=useMemo(()=>{
  const context={stream_id,asin,pin,baseline};
  return {pagination:'cursor' as const,preferences:(signal:AbortSignal)=>client.preferences(subscription,context,signal),
   decisions:(cursor:string|undefined,signal:AbortSignal)=>client.decisionPage(subscription,context,cursor,signal),
   save:(input:Parameters<typeof client.savePreferences>[2],signal:AbortSignal)=>client.savePreferences(subscription,context,input,signal),
   replace:replaceDecisionPage};
 },[subscription,stream_id,asin,pin,baseline]);
 return <AlertWorkspace key={auth.account!.id+subscription+stream_id} owner={auth.account!.id} verifying={verifying} api={api} editable native onSaved={onSaved}/>;
}

export function NativeAlertStatus({subscription,scope,revision}:{subscription:string;scope:NativeContext;revision:number}){
 const auth=useAuth(),owner=auth.account!.id,{stream_id,asin,pin,baseline}=scope;
 const [data,setData]=useState<NativeSettings|null>(null),[error,setError]=useState(''),[retry,setRetry]=useState(0);
 useEffect(()=>{
  const controller=new AbortController();setData(null);setError('');
  void client.preferences(subscription,{stream_id,asin,pin,baseline},controller.signal).then(value=>{if(!controller.signal.aborted)setData(value);}).catch((e:unknown)=>{
   if(controller.signal.aborted)return;
   const problem=e instanceof AuthError?e:new AuthError('invalid-response','Alert settings could not be validated.');auth.rejectRead(owner,problem);setError(problem.message);
  });return()=>controller.abort();
 },[owner,subscription,stream_id,asin,pin,baseline,revision,retry,auth.rejectRead]);
 if(error)return <div className="native-row-note" role="alert"><span>{error}</span><button className="text-link" onClick={()=>setRetry(n=>n+1)}>Retry alert status</button></div>;
 if(!data)return <span className="native-row-note" role="status">Reading alert settings…</span>;
 return <div className="native-alert-status"><span>Target <strong>{data.target_price?formatINR(data.target_price):'Off'}</strong></span><span>Restock <strong>{data.restock_enabled?'On':'Off'}</strong></span><small>Future evidence only · No external delivery</small></div>;
}
