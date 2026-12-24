/** Fail-closed owner snapshots, separate from execution authority and fictional plans. */
import { obj,uuid,int,date } from '../lib/tracking-contracts';
export const reasonLabels={RECURRING_DISABLED:'Recurring execution is disabled in this build',MONITORING_PAUSED:'Monitoring Paused',ACCOUNT_PAUSED:'Account requests paused',AUTHORIZATION_REQUIRED:'Authorization Required',EMERGENCY_STOP:'Operator emergency stop enabled',BUDGET_BLOCKED:'Budget Blocked',BILLING_UNCERTAIN:'Uncertain billing requires review; no refund or retry',PROVIDER_ERROR:'Provider Error',ASA_LIVE_BLOCKED:'ASA live operations blocked pending billing review',IN_FLIGHT:'An existing claim prevents overlapping work',RATE_LIMITED:'Provider rate cooldown applies',STALE_LEASE:'Expired work requires reviewed recovery'} as const;
export type Reason=keyof typeof reasonLabels;
export interface MonitoringData { subscription_id:string;provider:'clair'|'amazon-scraper-api';asin:string;pin:string|null;observed_at:string;subscription_status:'ACTIVE'|'PAUSED';account_requests_allowed:boolean;settings_configured:boolean;interval_seconds:number;interval_editable:boolean;saved_due_at:string;last_attempt_at:string|null;last_successful_at:string|null;provider_error:boolean;budget_status:'BLOCKED'|'VERIFIED_CAP_AVAILABLE';emergency_stop:boolean;reasons:Reason[];execution_enabled:false;external_delivery_enabled:false;next_eligible_at:null }
export interface OwnerSettings { paused:boolean;notifications_enabled:boolean;email_enabled:boolean;telegram_enabled:boolean;notification_mode:'CHANGE_ONLY'|'EVERY_CHECK';default_check_interval_seconds:number }
export type SettingsChanges=Partial<Omit<OwnerSettings,'notification_mode'>>;
export interface InternalNotification {id:string;event_id:string;product_id:string;state:'PENDING'|'CANCELED';created_at:string;eligible_now:boolean}
export interface TelegramStatus {binding:'NONE'|'TEST_ONLY';challenge_state:string;consented:boolean}
export const scenarios=['READY','PAUSED','BUDGET_EMPTY','UNCERTAIN_BILLING','EXPIRED_APPROVAL','CONCURRENT_CLAIM','EMERGENCY_STOP'] as const;
export type Scenario=typeof scenarios[number];
export interface SimulationData {scenario:Scenario;clock:string;planned_checks:number;items:{owner:string;product:string;outcome:'WOULD_CHECK'|'SHARED_CHECK'|'BLOCKED';reason:string;next_candidate_at:string|null}[];email_subject:string;email_body:string;telegram_body:string}
const fail=():never=>{throw new Error('Invalid private readiness contract.');};
const bool=(v:unknown)=>typeof v==='boolean'?v:fail();
const text=(v:unknown,max=3000)=>typeof v==='string'&&v.length>0&&v.length<=max?v:fail();
const nullableDate=(v:unknown)=>v===null?null:date(v);
export function monitoringResponse(value:unknown,id:string):MonitoringData{
 const r=obj(value),provider=r.provider,pin=r.pin;
 if(uuid(r.subscription_id)!==id||!['clair','amazon-scraper-api'].includes(String(provider))||typeof r.asin!=='string'||!/^[A-Z0-9]{10}$/.test(r.asin)||provider==='clair'&&(typeof pin!=='string'||!/^[1-9][0-9]{5}$/.test(pin))||provider==='amazon-scraper-api'&&pin!==null||!['ACTIVE','PAUSED'].includes(String(r.subscription_status))||r.execution_enabled!==false||r.external_delivery_enabled!==false||r.next_eligible_at!==null||!['BLOCKED','VERIFIED_CAP_AVAILABLE'].includes(String(r.budget_status))||!Array.isArray(r.reasons)||r.reasons.length>12||r.reasons.some(v=>typeof v!=='string'||!Object.hasOwn(reasonLabels,v))||new Set(r.reasons).size!==r.reasons.length)return fail();
 const reasons=r.reasons as Reason[];
 if(!reasons.includes('RECURRING_DISABLED')||!reasons.includes('AUTHORIZATION_REQUIRED')||r.subscription_status==='PAUSED'&&!reasons.includes('MONITORING_PAUSED')||r.budget_status==='BLOCKED'&&!reasons.includes('BUDGET_BLOCKED')||provider==='amazon-scraper-api'&&(!reasons.includes('ASA_LIVE_BLOCKED')||r.budget_status!=='BLOCKED')||r.interval_editable===true&&(provider!=='clair'||r.subscription_status!=='PAUSED'))return fail();
 return {subscription_id:id,provider:provider as MonitoringData['provider'],asin:r.asin,pin:pin as string|null,observed_at:date(r.observed_at),subscription_status:r.subscription_status as MonitoringData['subscription_status'],account_requests_allowed:bool(r.account_requests_allowed),settings_configured:bool(r.settings_configured),interval_seconds:int(r.interval_seconds,1,2147483647),interval_editable:bool(r.interval_editable),saved_due_at:date(r.saved_due_at),last_attempt_at:nullableDate(r.last_attempt_at),last_successful_at:nullableDate(r.last_successful_at),provider_error:bool(r.provider_error),budget_status:r.budget_status as MonitoringData['budget_status'],emergency_stop:bool(r.emergency_stop),reasons,execution_enabled:false,external_delivery_enabled:false,next_eligible_at:null};
}
export function ownerSettingsResponse(value:unknown):OwnerSettings{
 const r=obj(value),c=obj(r.capabilities);
 if(!['CHANGE_ONLY','EVERY_CHECK'].includes(String(r.notification_mode))||c.external_delivery_enabled!==false||c.every_check_supported!==false||c.interval_min_seconds!==60||c.interval_max_seconds!==2147483647||c.default_interval_scope!=='NEW_SUBSCRIPTIONS'||JSON.stringify(c.event_types)!=='["RESTOCK"]'||JSON.stringify(c.writable_notification_modes)!=='["CHANGE_ONLY"]')return fail();
 return {paused:bool(r.paused),notifications_enabled:bool(r.notifications_enabled),email_enabled:bool(r.email_enabled),telegram_enabled:bool(r.telegram_enabled),notification_mode:r.notification_mode as OwnerSettings['notification_mode'],default_check_interval_seconds:int(r.default_check_interval_seconds,1,2147483647)};
}
export function intervalValue(value:string):number{if(!/^[1-9][0-9]{0,9}$/.test(value))return fail();return int(Number(value),60,2147483647);}
export function preferenceChanges(saved:OwnerSettings,draft:OwnerSettings,interval:string):SettingsChanges{
 const candidate={paused:draft.paused,notifications_enabled:draft.notifications_enabled,email_enabled:draft.email_enabled,telegram_enabled:draft.telegram_enabled,
  default_check_interval_seconds:interval===String(saved.default_check_interval_seconds)?saved.default_check_interval_seconds:intervalValue(interval)};
 return Object.fromEntries(Object.entries(candidate).filter(([k,v])=>v!==saved[k as keyof OwnerSettings])) as SettingsChanges;
}
export function settingsChanges(value:unknown):SettingsChanges{
 const r=obj(value),keys=Object.keys(r),allowed=['paused','notifications_enabled','email_enabled','telegram_enabled','default_check_interval_seconds'];
 if(!keys.length||keys.some(k=>!allowed.includes(k)))return fail();
 return Object.fromEntries(keys.map(k=>[k,k==='default_check_interval_seconds'?int(r[k],60,2147483647):bool(r[k])])) as SettingsChanges;
}
export function internalNotifications(value:unknown):InternalNotification[]{
 const r=obj(value);if(!Array.isArray(r.items)||r.items.length>20)return fail();
 const items=r.items.map(v=>{const d=obj(v);if(d.channel!=='INTERNAL'||!['PENDING','CANCELED'].includes(String(d.state)))return fail();return {id:uuid(d.id),event_id:uuid(d.event_id),product_id:uuid(d.product_id),state:d.state as InternalNotification['state'],created_at:date(d.created_at),eligible_now:bool(d.eligible_now)};});
 if(new Set(items.map(d=>d.id)).size!==items.length)return fail();return items;
}
export function telegramStatus(value:unknown):TelegramStatus{
 const r=obj(value);if(r.externally_deliverable!==false||!['NONE','TEST_ONLY'].includes(String(r.binding))||!['NONE','PENDING','CONSUMED','FAILED','CANCELED','EXPIRED'].includes(String(r.challenge_state)))return fail();
 return {binding:r.binding as TelegramStatus['binding'],challenge_state:r.challenge_state as string,consented:bool(r.consented)};
}
export function simulationResponse(value:unknown,expected:Scenario):SimulationData{
 const r=obj(value);if(r.synthetic!==true||r.dispatch_allowed!==false||r.creates_jobs!==false||r.external_delivery_enabled!==false||r.scenario!==expected||!Array.isArray(r.items)||r.items.length!==3)return fail();
 const items=r.items.map(v=>{const d=obj(v);if(!['WOULD_CHECK','SHARED_CHECK','BLOCKED'].includes(String(d.outcome)))return fail();return {owner:text(d.owner,30),product:text(d.product,80),outcome:d.outcome as SimulationData['items'][number]['outcome'],reason:text(d.reason,200),next_candidate_at:nullableDate(d.next_candidate_at)};});
 const planned=int(r.planned_checks,0,2);if(items.filter(d=>d.outcome==='WOULD_CHECK').length!==planned)return fail();
 return {scenario:expected,clock:date(r.clock),planned_checks:planned,items,email_subject:text(r.email_subject),email_body:text(r.email_body),telegram_body:text(r.telegram_body)};
}
