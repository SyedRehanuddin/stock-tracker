import { AuthError } from '../lib/browser-auth';
import { obj,uuid,int,date,money,type Money } from '../lib/tracking-contracts';

export const deliveryStateLabels={PENDING:'Pending offline work · Not sent',RETRY:'Offline retry pending · Not sent',TEST_ACCEPTED:'Accepted by fake transport · Not sent',FAILED:'Offline work failed · Not sent',CANCELED:'Canceled · Not sent'} as const;
export const channelReasonLabels={TEST_READY:'Ready for isolated fake transport only',CHANNEL_DISABLED:'Tracking channel consent is off',RECIPIENT_VERIFICATION_REQUIRED:'Recipient verification required',OWNER_CONSENT_REQUIRED:'Recipient owner consent required',OPERATOR_AUTHORIZATION_REQUIRED:'Separate operator authorization required',REAL_DELIVERY_DISABLED:'Real delivery is disabled'} as const;
export interface DeliveryPreferenceInput {email_enabled:boolean;telegram_enabled:boolean}
export interface DeliveryPreferences extends DeliveryPreferenceInput {revision:string|null}
export interface DeliveryChannel {preference_enabled:boolean;recipient_verified:boolean;recipient_consented:boolean;authorization_present:boolean;provenance:'TEST_ONLY'|'NONE';reason:keyof typeof channelReasonLabels}
export interface DeliveryItem {id:string;kind:'RESTOCK'|'TARGET_PRICE';channel:'EMAIL'|'TELEGRAM';state:keyof typeof deliveryStateLabels;attempt_count:number;created_at:string;available_at:string;terminal_reason:null|'LOCAL_TEST_ACCEPTED'|'AUTHORIZATION_REVOKED'|'PERMANENT_FAILURE'|'ATTEMPTS_EXHAUSTED'|'AMBIGUOUS';origin:'OFFLINE_FIXTURE'|'MOCK';product:{asin:string|null;pin:string|null;provider:'clair'|'amazon-scraper-api'|'mock-stock'};check_completed_at:string|null;price:Money|null;can_cancel:boolean}
export interface DeliveryData {offline_only:true;external_delivery_enabled:false;real_delivery_authorized:false;preferences:DeliveryPreferences;channels:{EMAIL:DeliveryChannel;TELEGRAM:DeliveryChannel};items:DeliveryItem[];history_limit:20;has_more:boolean}
const invalid=():never=>{throw new AuthError('invalid-response','Offline delivery evidence could not be validated. No sample values were substituted.');};
function keys(r:Record<string,unknown>,expected:string[]){if(Object.keys(r).length!==expected.length||expected.some(k=>!Object.hasOwn(r,k)))return invalid();}
function bool(v:unknown):boolean {if(typeof v!=='boolean')return invalid();return v;}
function envelope(value:unknown){const r=obj(value);if(r.offline_only!==true||r.external_delivery_enabled!==false)return invalid();return r;}
function preferences(value:unknown):DeliveryPreferences {
 const r=obj(value);keys(r,['email_enabled','telegram_enabled','revision']);
 return {email_enabled:bool(r.email_enabled),telegram_enabled:bool(r.telegram_enabled),revision:r.revision===null?null:uuid(r.revision)};
}
export function deliveryPreferenceInput(value:unknown):DeliveryPreferenceInput {
 const r=obj(value);keys(r,['email_enabled','telegram_enabled']);return {email_enabled:bool(r.email_enabled),telegram_enabled:bool(r.telegram_enabled)};
}
function channel(value:unknown,enabled:boolean):DeliveryChannel {
 const r=obj(value);keys(r,['preference_enabled','recipient_verified','recipient_consented','authorization_present','provenance','reason']);
 const result={preference_enabled:bool(r.preference_enabled),recipient_verified:bool(r.recipient_verified),recipient_consented:bool(r.recipient_consented),authorization_present:bool(r.authorization_present),provenance:r.provenance,reason:r.reason};
 if(result.preference_enabled!==enabled||typeof result.provenance!=='string'||!['NONE','TEST_ONLY'].includes(result.provenance)||typeof result.reason!=='string'||!Object.hasOwn(channelReasonLabels,result.reason)||result.reason==='TEST_READY'&&(!enabled||!result.recipient_verified||!result.recipient_consented||!result.authorization_present||result.provenance!=='TEST_ONLY'))return invalid();
 return result as DeliveryChannel;
}
function item(value:unknown):DeliveryItem {
 const r=obj(value);keys(r,['id','kind','channel','state','attempt_count','created_at','available_at','terminal_reason','origin','product','check_completed_at','price','can_cancel']);
 if(typeof r.kind!=='string'||!['RESTOCK','TARGET_PRICE'].includes(r.kind)||typeof r.channel!=='string'||!['EMAIL','TELEGRAM'].includes(r.channel)||typeof r.state!=='string'||!Object.hasOwn(deliveryStateLabels,r.state)||typeof r.origin!=='string'||!['OFFLINE_FIXTURE','MOCK'].includes(r.origin))return invalid();
 const p=obj(r.product);keys(p,['asin','pin','provider']);
 if(typeof p.provider!=='string'||(r.origin==='MOCK'?(p.provider!=='mock-stock'||p.asin!==null||p.pin!==null):
  (typeof p.asin!=='string'||!/^[A-Z0-9]{10}$/.test(p.asin)||!['clair','amazon-scraper-api'].includes(p.provider)||(p.provider==='clair'?(typeof p.pin!=='string'||!/^[1-9]\d{5}$/.test(p.pin)):p.pin!==null))))return invalid();
 const terminal=r.terminal_reason,active=r.state==='PENDING'||r.state==='RETRY',canCancel=bool(r.can_cancel);
 if(canCancel&&!active||terminal!==null&&(typeof terminal!=='string'||!['LOCAL_TEST_ACCEPTED','AUTHORIZATION_REVOKED','PERMANENT_FAILURE','ATTEMPTS_EXHAUSTED','AMBIGUOUS'].includes(terminal))||active&&terminal!==null)return invalid();
 // Older mock processors did not persist terminal reasons. This is never inferred as acceptance.
 if(!(r.origin==='MOCK'&&terminal===null)&&(
  r.state==='TEST_ACCEPTED'&&terminal!=='LOCAL_TEST_ACCEPTED'||r.state==='CANCELED'&&terminal!=='AUTHORIZATION_REVOKED'||r.state==='FAILED'&&!['PERMANENT_FAILURE','ATTEMPTS_EXHAUSTED','AMBIGUOUS'].includes(terminal??'')))return invalid();
 if(r.price===undefined||r.check_completed_at===undefined)return invalid();
 return {id:uuid(r.id),kind:r.kind,channel:r.channel,state:r.state,attempt_count:int(r.attempt_count,0,r.channel==='EMAIL'?3:1),created_at:date(r.created_at),available_at:date(r.available_at),terminal_reason:terminal,origin:r.origin,product:{asin:p.asin,pin:p.pin,provider:p.provider},check_completed_at:r.check_completed_at===null?null:date(r.check_completed_at),price:money(r.price),can_cancel:canCancel} as DeliveryItem;
}
export function deliveryResponse(value:unknown):DeliveryData {
 try {
  const r=envelope(value);keys(r,['offline_only','external_delivery_enabled','real_delivery_authorized','preferences','channels','items','history_limit','has_more']);
  if(r.real_delivery_authorized!==false||r.history_limit!==20||!Array.isArray(r.items)||r.items.length>20)return invalid();
  const saved=preferences(r.preferences),channels=obj(r.channels);keys(channels,['EMAIL','TELEGRAM']);
  const items=r.items.map(item);if(new Set(items.map(i=>i.id)).size!==items.length)return invalid();
  return {offline_only:true,external_delivery_enabled:false,real_delivery_authorized:false,preferences:saved,channels:{EMAIL:channel(channels.EMAIL,saved.email_enabled),TELEGRAM:channel(channels.TELEGRAM,saved.telegram_enabled)},items,history_limit:20,has_more:bool(r.has_more)};
 }catch{return invalid();}
}
export function deliveryPreferencesReceipt(value:unknown,expected:DeliveryPreferenceInput):DeliveryPreferences {
 const r=envelope(value);keys(r,['offline_only','external_delivery_enabled','preferences']);const result=preferences(r.preferences);
 if(result.email_enabled!==expected.email_enabled||result.telegram_enabled!==expected.telegram_enabled)return invalid();return result;
}
export function deliveryCancelReceipt(value:unknown,expected:string):{id:string;state:'CANCELED'|'TEST_ACCEPTED'|'FAILED'} {
 const r=envelope(value);keys(r,['offline_only','external_delivery_enabled','id','state']);
 if(uuid(r.id)!==expected||typeof r.state!=='string'||!['CANCELED','TEST_ACCEPTED','FAILED'].includes(r.state))return invalid();return {id:expected,state:r.state as 'CANCELED'|'TEST_ACCEPTED'|'FAILED'};
}
