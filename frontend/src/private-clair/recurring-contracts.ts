/** Separate finite offline/native consent contracts. No funding or dispatch API. */
import { obj,uuid,int,date } from '../lib/tracking-contracts';
export const grantLabels={CONSENT_REQUIRED:'Owner consent required',READY:'Ready for an explicit offline step',WAITING:'Waiting for the saved interval',IN_FLIGHT:'Offline attempt in progress',RATE_LIMITED:'Provider cooldown',BUDGET_BLOCKED:'Free budget blocked',BLOCKED:'Operator authorization blocked',FAILED:'Stopped · reviewed recovery required',EXPIRED:'Consent expired',EXPIRING:'Insufficient time for a safe claim',EXHAUSTED:'Finite request limit reached',REVOKED:'Owner consent revoked'} as const;
export type GrantState=keyof typeof grantLabels;
export interface RecurringGrant {id:string;state:GrantState;expires_at:string;consented_at:string|null;revoked_at:string|null;max_checks:number;admitted_checks:number;interval_seconds:number;max_debit_micro_usd:number;next_candidate_at:string|null}
export interface LifecycleData {subscription_id:string;asin:string;pin:string|null;provider:'clair'|'amazon-scraper-api';offline_only:true;lifecycle_available:boolean;live_execution_enabled:false;external_delivery_enabled:false;reason:'OFFLINE_TEST_ONLY'|'TEST_TARGET_REQUIRED'|'ASA_BLOCKED';items:RecurringGrant[]}
const fail=():never=>{throw new Error('Invalid offline lifecycle contract.');};
const maybeDate=(v:unknown)=>v===null?null:date(v);
export function lifecycleResponse(value:unknown,id:string):LifecycleData{
 const r=obj(value);
 if(uuid(r.subscription_id)!==id||typeof r.asin!=='string'||!/^[A-Z0-9]{10}$/.test(r.asin)||!['clair','amazon-scraper-api'].includes(String(r.provider))||r.offline_only!==true||r.live_execution_enabled!==false||r.external_delivery_enabled!==false||typeof r.lifecycle_available!=='boolean'||!Array.isArray(r.items)||r.items.length>5)return fail();
 if(r.provider==='clair'?(typeof r.pin!=='string'||!/^[1-9][0-9]{5}$/.test(r.pin)):r.pin!==null)return fail();
 if(r.lifecycle_available?(r.provider!=='clair'||r.reason!=='OFFLINE_TEST_ONLY'):(r.items.length!==0||r.reason!==(r.provider==='clair'?'TEST_TARGET_REQUIRED':'ASA_BLOCKED')))return fail();
 const items=grantItems(r.items);
 return {subscription_id:id,asin:r.asin,pin:r.pin as string|null,provider:r.provider as LifecycleData['provider'],offline_only:true,lifecycle_available:r.lifecycle_available,live_execution_enabled:false,external_delivery_enabled:false,reason:r.reason as LifecycleData['reason'],items};
}
export function formatMicroUSD(value:number){
 int(value,1,34500);const digits=BigInt(value).toString().padStart(7,'0');return '$'+digits.slice(0,-6)+'.'+digits.slice(-6).replace(/0+$/,'');
}

function grantItems(value:unknown):RecurringGrant[]{
 if(!Array.isArray(value)||value.length>5)return fail();
 const items=value.map(value=>{
  const d=obj(value);if(typeof d.state!=='string'||!Object.hasOwn(grantLabels,d.state))return fail();
  const item={id:uuid(d.id),state:d.state as GrantState,expires_at:date(d.expires_at),consented_at:maybeDate(d.consented_at),revoked_at:maybeDate(d.revoked_at),max_checks:int(d.max_checks,1,3),admitted_checks:int(d.admitted_checks,0,3),interval_seconds:int(d.interval_seconds,90,300),max_debit_micro_usd:int(d.max_debit_micro_usd,1,34500),next_candidate_at:maybeDate(d.next_candidate_at)};
  if(item.admitted_checks>item.max_checks||item.max_debit_micro_usd>item.max_checks*11500||item.max_debit_micro_usd%item.max_checks!==0||item.state==='CONSENT_REQUIRED'&&item.consented_at!==null||['READY','WAITING','IN_FLIGHT','EXHAUSTED','EXPIRING','RATE_LIMITED','BUDGET_BLOCKED'].includes(item.state)&&item.consented_at===null||item.state==='REVOKED'&&item.revoked_at===null||item.revoked_at!==null&&item.state!=='REVOKED'||item.consented_at!==null&&Date.parse(item.consented_at)>=Date.parse(item.expires_at)||!['READY','WAITING'].includes(item.state)&&item.next_candidate_at!==null||item.next_candidate_at!==null&&Date.parse(item.next_candidate_at)+90000>Date.parse(item.expires_at))return fail();
  if(item.state==='EXHAUSTED'&&item.admitted_checks!==item.max_checks)return fail();
  return item;
 });
 if(new Set(items.map(d=>d.id)).size!==items.length)return fail();
 return items;
}
export interface NativeLifecycleData extends Omit<LifecycleData,'offline_only'|'reason'|'provider'|'pin'|'lifecycle_available'>{
 offline_only:false;source_origin:'NATIVE_HTTPS';automatic_monitoring:false;reason:'NATIVE_PILOT_ONLY';provider:'clair';pin:string;lifecycle_available:true;
}
export type PlanLifecycle=LifecycleData|NativeLifecycleData;
export function nativeLifecycleResponse(value:unknown,id:string):NativeLifecycleData{
 const r=obj(value);
 if(uuid(r.subscription_id)!==id||typeof r.asin!=='string'||!/^[A-Z0-9]{10}$/.test(r.asin)||r.provider!=='clair'||typeof r.pin!=='string'||!/^[1-9][0-9]{5}$/.test(r.pin)||r.offline_only!==false||r.source_origin!=='NATIVE_HTTPS'||r.automatic_monitoring!==false||r.live_execution_enabled!==false||r.external_delivery_enabled!==false||r.lifecycle_available!==true||r.reason!=='NATIVE_PILOT_ONLY')return fail();
 return {subscription_id:id,asin:r.asin,pin:r.pin,provider:'clair',offline_only:false,source_origin:'NATIVE_HTTPS',automatic_monitoring:false,lifecycle_available:true,live_execution_enabled:false,external_delivery_enabled:false,reason:'NATIVE_PILOT_ONLY',items:grantItems(r.items)};
}
