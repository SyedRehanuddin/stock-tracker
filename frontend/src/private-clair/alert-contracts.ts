/** Private native evidence contracts. Never accepted by the public preview client. */
import { AuthError } from '../lib/browser-auth';
import { obj,uuid,int,money,date } from '../lib/tracking-contracts';
import type { PreferenceInput,Decision } from '../lib/alert-contracts';
import type { NativeContext } from './client';
export interface NativeSettings extends NativeContext,PreferenceInput { subscription_id:string;configured:boolean;revision:string|null;baseline_sequence:number|null }
export interface NativeDecisionPage extends NativeContext { subscription_id:string;items:Decision[];snapshot_sequence:number;next_sequence:number|null }
const fail=():never=>{throw new AuthError('invalid-response','Private alert evidence is invalid. No outcomes were substituted.');};
function base(value:unknown,subscription:string,expected:NativeContext){
 const r=obj(value);
 if(uuid(r.subscription_id).toLowerCase()!==subscription.toLowerCase()||uuid(r.stream_id)!==expected.stream_id||r.asin!==expected.asin||r.pin!==expected.pin||r.baseline!==expected.baseline||r.source_origin!=='NATIVE_HTTPS'||r.automatic_monitoring!==false||r.delivery_allowed!==false||r.notice!=='Private alert eligibility only; monitoring and external delivery remain disabled.')return fail();
 return r;
}
export function nativeSettings(value:unknown,subscription:string,expected:NativeContext):NativeSettings{
 const r=base(value,subscription,expected);
 if(typeof r.configured!=='boolean'||typeof r.restock_enabled!=='boolean'||!Object.hasOwn(r,'target_price')||!Object.hasOwn(r,'revision')||!Object.hasOwn(r,'baseline_sequence'))return fail();
 const target=money(r.target_price),revision=r.revision===null?null:uuid(r.revision),baseline=r.baseline_sequence===null?null:int(r.baseline_sequence);
 if(r.configured?revision===null||baseline===null:revision!==null||baseline!==null||target!==null||r.restock_enabled)return fail();
 return {...expected,subscription_id:subscription,configured:r.configured,revision,baseline_sequence:baseline,target_price:target,restock_enabled:r.restock_enabled};
}
export function nativeDecisions(value:unknown,subscription:string,expected:NativeContext):NativeDecisionPage{
 const r=base(value,subscription,expected),snapshot=int(r.snapshot_sequence);
 if(!Array.isArray(r.items)||r.items.length>100)return fail();
 const items=r.items.map((value):Decision=>{
  const d=obj(value),kind=d.kind as Decision['kind'],sequence=int(d.triggering_sequence,1),previous=d.previous_sequence===null?null:int(d.previous_sequence,1),target=money(d.target_price);
  if(d.origin!=='NATIVE_HTTPS'||d.delivery_allowed!==false||!['TARGET_PRICE','RESTOCK','ALREADY_MET','NO_ALERT'].includes(kind)||sequence>snapshot||previous!==null&&previous!==sequence-1||['TARGET_PRICE','RESTOCK'].includes(kind)&&previous===null||['TARGET_PRICE','ALREADY_MET'].includes(kind)&&target===null)return fail();
  return {id:uuid(d.id),kind,triggering_sequence:sequence,previous_sequence:previous,target_price:target,created_at:date(d.created_at)};
 });
 const next=r.next_sequence===null?null:int(r.next_sequence,1);
 if(items.some((d,i)=>i>0&&d.triggering_sequence<=items[i-1].triggering_sequence)||new Set(items.map(d=>d.id)).size!==items.length||next!==null&&(next!==items.at(-1)?.triggering_sequence||next>=snapshot))return fail();
 return {...expected,subscription_id:subscription,items,snapshot_sequence:snapshot,next_sequence:next};
}
export function mergeNativeDecisions(a:NativeDecisionPage,b:NativeDecisionPage):NativeDecisionPage{
 if(a.subscription_id!==b.subscription_id||a.stream_id!==b.stream_id||a.asin!==b.asin||a.pin!==b.pin||a.baseline!==b.baseline||a.snapshot_sequence!==b.snapshot_sequence||a.next_sequence===null||!b.items.length||b.items[0].triggering_sequence<=a.next_sequence||a.items.length+b.items.length>500||b.items.some(d=>a.items.some(old=>old.id===d.id)))return fail();
 return {...b,items:[...a.items,...b.items]};
}
