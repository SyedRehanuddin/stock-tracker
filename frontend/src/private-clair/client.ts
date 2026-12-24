/** Separate private reader. Never imported by the normal app or its API allowlist. */
import { AuthError, boundedTrackingJson } from '../lib/browser-auth';
import { localTrackingOrigin } from '../lib/tracking-paths';
import { obj, uuid, int, point, extrema, amountUnits, type Point, type Extrema } from '../lib/tracking-contracts';
import type { EntryResponse } from '../lib/contracts';
import { isClairEntry } from '../lib/watchlist';
import { targetInput,type PreferenceInput } from '../lib/alert-contracts';
import { nativeSettings,nativeDecisions } from './alert-contracts';
import { monitoringResponse,ownerSettingsResponse,settingsChanges,internalNotifications,telegramStatus,simulationResponse,scenarios,type MonitoringData,type SettingsChanges,type Scenario } from './monitoring-contracts';
import { trackingSettingsResponse } from '../lib/watchlist-contracts';
import { lifecycleResponse,nativeLifecycleResponse,grantLabels,type LifecycleData,type NativeLifecycleData } from './recurring-contracts';
import { deliveryResponse,deliveryPreferenceInput,deliveryPreferencesReceipt,deliveryCancelReceipt,type DeliveryData,type DeliveryPreferenceInput } from './delivery-contracts';
import {nativeHistoryPage,nativeDecisionBrowsePage,opaqueCursor,type NativeHistoryPage} from './history-pages';
export interface NativeContext { stream_id: string; asin: string; pin: string; baseline: string }
export interface NativeHistory extends NativeContext { items: Point[]; extrema: Extrema; snapshot_sequence: number; next_sequence: number | null }
const invalid = (): never => { throw new AuthError('invalid-response', 'Private receipt evidence is invalid. No sample values were substituted.'); };
function context(value: unknown): NativeContext {
  const r = obj(value);
  if (typeof r.asin !== 'string' || !/^[A-Z0-9]{10}$/.test(r.asin) || typeof r.pin !== 'string' || !/^[1-9]\d{5}$/.test(r.pin) || r.baseline !== 'clair-pin-provider-receipt-v1') return invalid();
  return { stream_id: uuid(r.stream_id), asin: r.asin, pin: r.pin, baseline: r.baseline };
}
function envelope(value: unknown) { const r = obj(value); if (r.source_origin !== 'NATIVE_HTTPS' || r.automatic_monitoring !== false) return invalid(); return r; }
function same(a: NativeContext, b: NativeContext) { return a.stream_id === b.stream_id && a.asin === b.asin && a.pin === b.pin && a.baseline === b.baseline; }
function complete(data: NativeHistory) {
  if (data.next_sequence !== null) return;
  const values = data.items.flatMap(p => p.price ? [amountUnits(p.price.amount)] : []);
  const low = values.reduce((a, b) => a < b ? a : b, values[0]), high = values.reduce((a, b) => a > b ? a : b, values[0]);
  if (data.items.length !== data.extrema.observation_count || values.length !== data.extrema.price_count || values.length && (low !== amountUnits(data.extrema.lowest!.amount) || high !== amountUnits(data.extrema.highest!.amount))) return invalid();
}
export function nativeHistory(value: unknown, expected: NativeContext): NativeHistory {
  const r = envelope(value), c = context(r), e = extrema(r.extrema), snapshot = int(r.snapshot_sequence);
  if (!same(c, expected) || !Array.isArray(r.items) || r.items.length > 100 || r.notice !== 'Private saved provider receipts; not continuous monitoring or independently verified source freshness.') return invalid();
  const items = r.items.map(point), next = r.next_sequence == null ? null : int(r.next_sequence, 1);
  if (items.length > e.observation_count || e.observation_count === 0 && snapshot !== 0 || items.some((p, i) => p.sequence > snapshot || i > 0 && (p.sequence <= items[i - 1].sequence || Date.parse(p.check_completed_at) < Date.parse(items[i - 1].check_completed_at))) || new Set(items.map(p => p.observation_id)).size !== items.length || next !== null && (next !== items.at(-1)?.sequence || next >= snapshot)) return invalid();
  return { ...c, items, extrema: e, snapshot_sequence: snapshot, next_sequence: next };
}
export function mergeNative(first: NativeHistory, next: NativeHistory): NativeHistory {
  if (!same(first, next) || first.snapshot_sequence !== next.snapshot_sequence || JSON.stringify(first.extrema) !== JSON.stringify(next.extrema) || first.next_sequence === null || !next.items.length || next.items[0].sequence <= (first.items.at(-1)?.sequence ?? 0) || first.items.length > 0 && Date.parse(next.items[0].check_completed_at) < Date.parse(first.items.at(-1)!.check_completed_at) || next.items.some(p => first.items.some(q => p.observation_id === q.observation_id))) return invalid();
  const result = { ...next, items: [...first.items, ...next.items] };
  if (result.items.length > 500 || result.items.length > result.extrema.observation_count || result.next_sequence === null && result.items.length !== result.extrema.observation_count) return invalid();
  complete(result);
  return result;
}

/** Read saved receipts only: at most one discovery + five 100-point pages. */
export async function ownedNativeSnapshot(client: ReturnType<typeof createPrivateClairClient>, entry: EntryResponse, signal: AbortSignal): Promise<NativeHistory | null> {
  if (!isClairEntry(entry)) throw new AuthError('blocked', 'Only this product’s Clair PIN context can load here. ASA and fictional histories stay separate.');
  const scopes = await client.streams(entry.subscription_id, signal);
  if (!scopes.length) return null;
  if (scopes.length !== 1 || scopes[0].asin !== entry.product.product_id || 'PIN:'+scopes[0].pin !== entry.product.context.delivery_region) return invalid();
  let history = await client.history(entry.subscription_id, scopes[0], undefined, 0, signal);
  for (let pages = 1; history.next_sequence !== null && pages < 5; pages++) {
    if (signal.aborted) throw new AuthError('canceled', 'Saved-history read canceled.');
    history = mergeNative(history, await client.history(entry.subscription_id, scopes[0], history.snapshot_sequence, history.next_sequence, signal));
  }
  if (history.next_sequence !== null) throw new AuthError('history-limit', 'This snapshot did not fit five bounded pages. No partial latest price or totals are shown.');
  return history;
}

export function receiptSummary(history: NativeHistory) {
  if (history.next_sequence !== null) return invalid();
  complete(history);
  return { latest: history.items.at(-1) ?? null, lastSuccessful: [...history.items].reverse().find(p => p.availability !== 'UNKNOWN' && p.observed_at !== null) ?? null };
}
/** Private UI discovery and exactly one newest bounded page. Legacy helper stays compatible. */
export async function ownedNativeFirstPage(client:ReturnType<typeof createPrivateClairClient>,entry:EntryResponse,signal:AbortSignal):Promise<NativeHistoryPage|null>{
  if(!isClairEntry(entry))throw new AuthError('blocked','Only this product’s Clair PIN context can load here.');
  const scopes=await client.streams(entry.subscription_id,signal);
  if(!scopes.length)return null;
  if(scopes.length!==1||scopes[0].asin!==entry.product.product_id||'PIN:'+scopes[0].pin!==entry.product.context.delivery_region)return invalid();
  return client.historyPage(entry.subscription_id,scopes[0],undefined,signal);
}
export async function ownedReadiness(client:ReturnType<typeof createPrivateClairClient>,entry:EntryResponse,signal?:AbortSignal){
  const value=await client.readiness(entry.subscription_id,signal);
  if(entry.product.simulated||entry.product.namespace!=='amazon-in'||value.asin!==entry.product.product_id||
    (entry.product.context.delivery_region==='GENERAL'?(value.provider!=='amazon-scraper-api'||value.pin!==null):
      (value.provider!=='clair'||'PIN:'+value.pin!==entry.product.context.delivery_region)))return invalid();
  return value;
}
export async function ownedLifecycle(client:ReturnType<typeof createPrivateClairClient>,entry:EntryResponse,signal?:AbortSignal){
  const data=await client.recurring(entry.subscription_id,signal);
  if(entry.product.simulated||entry.product.namespace!=='amazon-in'||data.asin!==entry.product.product_id||
    (entry.product.context.delivery_region==='GENERAL'?(data.provider!=='amazon-scraper-api'||data.pin!==null):
      (data.provider!=='clair'||'PIN:'+data.pin!==entry.product.context.delivery_region)))return invalid();
  return data;
}
export async function ownedNativeLifecycle(client:ReturnType<typeof createPrivateClairClient>,entry:EntryResponse,signal?:AbortSignal){
 if(!isClairEntry(entry))return invalid();
 const data=await client.nativeRecurring(entry.subscription_id,signal);
 if(data.asin!==entry.product.product_id||'PIN:'+data.pin!==entry.product.context.delivery_region)return invalid();
 return data;
}
export function privatePath(subscription: string, scope: NativeContext, through?: number, after = 0): string {
  uuid(subscription); context(scope); int(after); if (through !== undefined) int(through);
  const p = new URLSearchParams({ stream_id: scope.stream_id, limit: '100', after_sequence: String(after) });
  if (through !== undefined) p.set('through_sequence', String(through));
  return `/api/watchlist/${subscription}/clair-private/history?${p}`;
}
export function createPrivateClairClient(transport: typeof fetch = fetch, origin: () => string = () => location.origin) {
  async function read(path: string, signal?: AbortSignal, write?: {body:PreferenceInput|SettingsChanges|DeliveryPreferenceInput|{interval_seconds:number}|{enabled:boolean}|{cancel:true};proof:string;method?:'PUT'|'PATCH'|'POST'}, browsing=false) {
    if (!localTrackingOrigin(origin())) throw new AuthError('blocked', 'Private history requires trusted loopback HTTPS.');
    // Only generated private paths or the fixed CSRF bootstrap enter this closure.
    const headers:Record<string,string>={Accept:'application/json'};
    if(path==='/api/browser/auth/csrf')headers['X-StockTracker-CSRF']='bootstrap';
    if(write){headers['Content-Type']='application/json';headers['X-CSRF-Token']=write.proof;}
    let response:Response;
    try{response = await transport(path, { method: write?(write.method??'PUT'):'GET', credentials: 'same-origin', redirect: 'error', cache: 'no-store', headers, referrerPolicy: 'same-origin', signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(12000)]) : AbortSignal.timeout(12000),...(write?{body:JSON.stringify(write.body)}:{}) });}
    catch{throw new AuthError(write?'uncertain':'unavailable',write?'The save could not be confirmed. Reload settings before another attempt.':'Private saved data could not load. Retry deliberately.');}
    if (response.status === 401) throw new AuthError('session-expired', 'Your session expired. Sign in again.');
    if(write&&response.status===403)throw new AuthError('csrf','The security check was rejected. Check your session before another save.');
    if(response.status===429){const value=response.headers.get('retry-after');throw new AuthError('rate-limited','Too many local requests. Wait before trying again.',value&&/^\d{1,5}$/.test(value)?Math.min(86400,Number(value)):60);}
    if(write&&[413,422].includes(response.status))throw new AuthError('validation','Use supported settings and the exact saved context. No automatic retry was made.');
    if(write&&response.status===409)throw new AuthError('conflict','Settings conflicted with current data. Reload before another save.');
    if (response.status === 404 || response.status === 403) throw new AuthError('not-found', 'Private history is disabled or not accessible to this account.');
    if(browsing&&response.status===422)throw new AuthError('validation','This browsing snapshot is expired or invalid for the current session or context. Reload the latest snapshot deliberately.');
    if (response.status === 413) throw new AuthError('history-limit', browsing?'This page exceeds the bounded response size. Reload the latest snapshot deliberately.':'This snapshot exceeds the 500-observation or 128-KiB limit. No partial totals are shown.');
    if (!response.ok) throw new AuthError(write?'uncertain':'unavailable',write?'The save could not be confirmed. Reload saved state before another attempt.':'Private history is unavailable. Retry deliberately.');
    if (response.status !== 200 || response.headers.get('content-type')?.split(';')[0] !== 'application/json') return invalid();
    return boundedTrackingJson(response);
  }
  async function mutate<T>(path:string,method:'PUT'|'PATCH'|'POST',body:SettingsChanges|DeliveryPreferenceInput|{interval_seconds:number}|{enabled:boolean}|{cancel:true},validate:(value:unknown)=>T,signal?:AbortSignal){
    const proof=obj(await read('/api/browser/auth/csrf',signal));
    if(typeof proof.csrf_token!=='string'||!proof.csrf_token||proof.csrf_token.length>4096||/\s/u.test(proof.csrf_token))return invalid();
    if(signal?.aborted)throw new AuthError('uncertain','The action was interrupted. Reload saved state before another attempt.');
    try{return validate(await read(path,signal,{method,body,proof:proof.csrf_token}));}
    catch(e){if(e instanceof AuthError&&e.kind!=='invalid-response')throw e;throw new AuthError('uncertain','The settings response could not be confirmed. Reload before another attempt.');}
  }
  return {
    async historyPage(subscription:string,scope:NativeContext,cursor?:string,signal?:AbortSignal){
      uuid(subscription);context(scope);const query=new URLSearchParams({stream_id:scope.stream_id,limit:'100'});
      if(cursor!==undefined){const token=opaqueCursor(cursor);if(token===null)return invalid();query.set('cursor',token);}
      const result=nativeHistoryPage(await read(`/api/watchlist/${subscription}/clair-private/history-pages?${query}`,signal,undefined,true),scope);
      if(cursor===undefined&&result.previous_cursor!==null)return invalid();return result;
    },
    async decisionPage(subscription:string,scope:NativeContext,cursor?:string,signal?:AbortSignal){
      uuid(subscription);context(scope);const query=new URLSearchParams({limit:'100'});
      if(cursor!==undefined){const token=opaqueCursor(cursor);if(token===null)return invalid();query.set('cursor',token);}
      const result=nativeDecisionBrowsePage(await read(`/api/watchlist/${subscription}/clair-private/streams/${scope.stream_id}/alert-decision-pages?${query}`,signal,undefined,true),subscription,scope);
      if(cursor===undefined&&result.previous_cursor!==null)return invalid();return result;
    },
    async delivery(signal?:AbortSignal){return deliveryResponse(await read('/api/notification-private',signal));},
    async saveDeliveryPreferences(input:DeliveryPreferenceInput,signal?:AbortSignal){
      let body:DeliveryPreferenceInput;try{body=deliveryPreferenceInput(input);}catch{throw new AuthError('validation','Choose explicit Email and Telegram tracking consent only.');}
      return mutate('/api/notification-private/preferences','PUT',body,value=>deliveryPreferencesReceipt(value,body),signal);
    },
    async cancelDelivery(data:DeliveryData,id:string,signal?:AbortSignal){
      let saved:DeliveryData;try{saved=deliveryResponse(data);uuid(id);}catch{throw new AuthError('blocked','Reload valid offline delivery history before canceling.');}
      if(!saved.items.some(item=>item.id===id&&item.can_cancel))throw new AuthError('blocked','Only an existing cancellable offline delivery record can be canceled.');
      return mutate('/api/notification-private/'+id+'/cancel','POST',{cancel:true},value=>deliveryCancelReceipt(value,id),signal);
    },
    async recurring(subscription:string,signal?:AbortSignal){uuid(subscription);return lifecycleResponse(await read('/api/monitoring-private/subscriptions/'+subscription+'/recurring',signal),subscription);},
    async recurringConsent(data:LifecycleData,grant:string,enabled:boolean,signal?:AbortSignal){
      uuid(data.subscription_id);uuid(grant);
      const plan=data.items.find(p=>p.id===grant);
      if(typeof enabled!=='boolean'||!data.lifecycle_available||data.provider!=='clair'||!plan||plan.state==='REVOKED'||enabled&&plan.state!=='CONSENT_REQUIRED')throw new AuthError('blocked','Only an existing reviewed offline test plan can receive explicit consent. Live monitoring stays PAUSED.');
      return mutate('/api/monitoring-private/subscriptions/'+data.subscription_id+'/recurring/'+grant,'PUT',{enabled},value=>{
        const r=obj(value);if(uuid(r.grant_id)!==grant||r.live_execution_enabled!==false||typeof r.state!=='string'||!Object.hasOwn(grantLabels,r.state)||!enabled&&r.state!=='REVOKED')return invalid();return {grant_id:grant,state:r.state};
      },signal);
    },
    async nativeRecurring(subscription:string,signal?:AbortSignal){uuid(subscription);return nativeLifecycleResponse(await read('/api/monitoring-private/subscriptions/'+subscription+'/native-recurring',signal),subscription);},
    async nativeRecurringConsent(data:NativeLifecycleData,grant:string,enabled:boolean,signal?:AbortSignal){
      uuid(grant);const saved=nativeLifecycleResponse(data,data.subscription_id),plan=saved.items.find(p=>p.id===grant);
      if(typeof enabled!=='boolean'||!plan||plan.state==='REVOKED'||enabled&&plan.state!=='CONSENT_REQUIRED')throw new AuthError('blocked','Reload an existing reviewed native plan before explicit consent.');
      return mutate('/api/monitoring-private/subscriptions/'+saved.subscription_id+'/native-recurring/'+grant,'PUT',{enabled},value=>{
        const r=obj(value);if(uuid(r.grant_id)!==grant||r.live_execution_enabled!==false||typeof r.state!=='string'||!Object.hasOwn(grantLabels,r.state)||!enabled&&r.state!=='REVOKED')return invalid();return {grant_id:grant,state:r.state};
      },signal);
    },
    async readiness(subscription:string,signal?:AbortSignal){uuid(subscription);return monitoringResponse(await read('/api/monitoring-private/subscriptions/'+subscription,signal),subscription);},
    async settings(signal?:AbortSignal){return ownerSettingsResponse(await read('/api/settings',signal));},
    async saveSettings(input:SettingsChanges,signal?:AbortSignal){
      let body:SettingsChanges;try{body=settingsChanges(input);}catch{throw new AuthError('validation','Use supported account preferences and whole-second intervals from 60 to 2,147,483,647.');}
      return mutate('/api/settings','PATCH',body,value=>{const saved=ownerSettingsResponse(value);if(Object.entries(body).some(([k,v])=>saved[k as keyof typeof saved]!==v))return invalid();return saved;},signal);
    },
    async saveFrequency(data:MonitoringData,seconds:number,signal?:AbortSignal){
      uuid(data.subscription_id);
      if(data.provider!=='clair'||data.subscription_status!=='PAUSED'||!data.interval_editable)throw new AuthError('blocked','Only a PAUSED Clair subscription can save a desired frequency. ASA remains blocked.');
      try{int(seconds,60,2147483647);}catch{throw new AuthError('validation','Use a whole-second interval from 60 to 2,147,483,647.');}
      return mutate('/api/monitoring-private/subscriptions/'+data.subscription_id+'/interval','PUT',{interval_seconds:seconds},value=>{
        const saved=trackingSettingsResponse(value,data.subscription_id);if(saved.status!=='PAUSED'||!saved.paused||saved.interval_seconds!==seconds||saved.next_check_at!==data.saved_due_at)return invalid();return saved;
      },signal);
    },
    async notifications(signal?:AbortSignal){return internalNotifications(await read('/api/notifications?limit=20',signal));},
    async telegramStatus(signal?:AbortSignal){return telegramStatus(await read('/api/telegram/link/status',signal));},
    async simulate(scenario:Scenario,signal?:AbortSignal){if(!scenarios.includes(scenario))return invalid();return simulationResponse(await read('/api/monitoring-private/simulation?'+new URLSearchParams({scenario}),signal),scenario);},
    async preferences(subscription:string,scope:NativeContext,signal?:AbortSignal){
      const path=alertPath(subscription,scope,'alert-preferences');
      return nativeSettings(await read(path,signal),subscription,scope);
    },
    async decisions(subscription:string,scope:NativeContext,through?:number,after=0,signal?:AbortSignal){
      int(after);if(through!==undefined)int(through);
      const query=new URLSearchParams({limit:'50',after_sequence:String(after)});if(through!==undefined)query.set('through_sequence',String(through));
      const result=nativeDecisions(await read(alertPath(subscription,scope,'alert-decisions')+'?'+query,signal),subscription,scope);
      if(through!==undefined&&result.snapshot_sequence!==through||result.items.some(d=>d.triggering_sequence<=after))return invalid();return result;
    },
    async savePreferences(subscription:string,scope:NativeContext,input:PreferenceInput,signal?:AbortSignal){
      const path=alertPath(subscription,scope,'alert-preferences');
      let body:PreferenceInput;
      try{body=targetInput(input.target_price!==null,input.target_price?.amount??'',input.restock_enabled);if(input.target_price!==null&&input.target_price.currency!=='INR')return invalid();}
      catch{throw new AuthError('validation','Use an exact INR amount with up to six decimal places.');}
      const csrf=obj(await read('/api/browser/auth/csrf',signal));
      if(typeof csrf.csrf_token!=='string'||!csrf.csrf_token||csrf.csrf_token.length>4096||/\s/u.test(csrf.csrf_token))return invalid();
      try{
        const saved=nativeSettings(await read(path,signal,{body,proof:csrf.csrf_token}),subscription,scope);
        if(!saved.configured||saved.restock_enabled!==body.restock_enabled||(saved.target_price===null)!==(body.target_price===null)||saved.target_price&&body.target_price&&amountUnits(saved.target_price.amount)!==amountUnits(body.target_price.amount))return invalid();
        return {...saved,revision:saved.revision!,baseline_sequence:saved.baseline_sequence!};
      }catch(e){if(e instanceof AuthError&&e.kind!=='invalid-response')throw e;throw new AuthError('uncertain','The save response could not be confirmed. Reload settings before another attempt.');}
    },
    async streams(subscription: string, signal?: AbortSignal) {
      uuid(subscription);
      const r = envelope(await read(`/api/watchlist/${subscription}/clair-private/streams`, signal));
      if (!Array.isArray(r.items) || r.items.length > 50) return invalid();
      const items = r.items.map(context); if (new Set(items.map(p => p.stream_id)).size !== items.length) return invalid(); return items;
    },
    async history(subscription: string, scope: NativeContext, through?: number, after = 0, signal?: AbortSignal) {
      const result = nativeHistory(await read(privatePath(subscription, scope, through, after), signal), scope);
      if (through !== undefined && result.snapshot_sequence !== through || result.items.some(p => p.sequence <= after) || result.next_sequence === null && after === 0 && result.items.length !== result.extrema.observation_count) return invalid();
      if (after === 0) complete(result);
      return result;
    },
  };
}

function alertPath(subscription:string,scope:NativeContext,suffix:'alert-preferences'|'alert-decisions'){
  uuid(subscription);context(scope);
  return `/api/watchlist/${subscription}/clair-private/streams/${scope.stream_id}/${suffix}`;
}
