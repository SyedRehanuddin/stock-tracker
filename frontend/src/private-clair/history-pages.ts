/** Bounded native browsing only. Legacy and public preview contracts remain separate. */
import {AuthError} from '../lib/browser-auth';
import {amountUnits,date,int,money,obj,point,uuid,type Extrema,type Point} from '../lib/tracking-contracts';
import {nativeDecisions} from './alert-contracts';
import type {NativeContext} from './client';
import type {Decision} from '../lib/alert-contracts';

export interface CursorPage {snapshot_sequence:number;snapshot_expires_at:string;next_cursor:string|null;previous_cursor:string|null}
export type PageDirection='older'|'newer';
export interface NativeHistoryPage extends NativeContext,CursorPage {items:Point[];extrema:Extrema;latest_point:Point|null;last_successful_point:Point|null;last_successful_price_point:Point|null}
export interface NativeDecisionBrowsePage extends NativeContext,CursorPage {subscription_id:string;items:Decision[]}
const fail=():never=>{throw new AuthError('invalid-response','Private browsing evidence is inconsistent. Reload the latest snapshot deliberately.');};
export function opaqueCursor(value:unknown):string|null {
 if(value===null)return null;
 if(typeof value!=='string'||value.length<1||value.length>4096||!/^[A-Za-z0-9_-]+$/.test(value))return fail();
 return value;
}
function snapshot(r:Record<string,unknown>,now:number):CursorPage {
 const expires=date(r.snapshot_expires_at);
 if(Date.parse(expires)<=now)throw new AuthError('validation','This browsing snapshot has expired. Reload the latest snapshot to continue.');
 if(Date.parse(expires)>now+16*60*1000)return fail();
 const next=opaqueCursor(r.next_cursor),previous=opaqueCursor(r.previous_cursor);
 if(next!==null&&next===previous)return fail();
 return {snapshot_sequence:int(r.snapshot_sequence),snapshot_expires_at:expires,next_cursor:next,previous_cursor:previous};
}
function sameContext(a:NativeContext,b:NativeContext){return a.stream_id===b.stream_id&&a.asin===b.asin&&a.pin===b.pin&&a.baseline===b.baseline;}
function samePoint(a:Point|null,b:Point|null){return JSON.stringify(a)===JSON.stringify(b);}
function before(a:Point,b:Point){return a.sequence<=b.sequence&&Date.parse(a.check_completed_at)<=Date.parse(b.check_completed_at);}
function nativePoint(value:unknown):Point {
 const r=obj(value);
 if(['observation_id','sequence','availability','check_started_at','check_completed_at','observed_at','price','gap_reason'].some(key=>!Object.hasOwn(r,key)||r[key]===undefined)||typeof r.availability!=='string'||r.gap_reason!==null&&typeof r.gap_reason!=='string')return fail();
 return point(r);
}
export function nativeHistoryPage(value:unknown,expected:NativeContext,now=Date.now()):NativeHistoryPage {
 const r=obj(value),s=snapshot(r,now);
 if(uuid(r.stream_id)!==expected.stream_id||r.asin!==expected.asin||r.pin!==expected.pin||r.baseline!==expected.baseline||r.source_origin!=='NATIVE_HTTPS'||r.automatic_monitoring!==false||r.notice!=='Private saved provider receipts; not continuous monitoring or independently verified source freshness.'||!Array.isArray(r.items)||r.items.length>100)return fail();
 const raw=obj(r.extrema),e:Extrema={lowest:money(raw.lowest),highest:money(raw.highest),observation_count:int(raw.observation_count),price_count:int(raw.price_count)};
 if(!Object.hasOwn(raw,'lowest')||!Object.hasOwn(raw,'highest')||e.price_count>e.observation_count||e.observation_count>s.snapshot_sequence||(e.price_count===0?e.lowest!==null||e.highest!==null:!e.lowest||!e.highest||amountUnits(e.lowest.amount)>amountUnits(e.highest.amount)))return fail();
 const items=r.items.map(nativePoint);
 const summary=(key:string)=>r[key]===null?null:nativePoint(r[key]);
 const latest=summary('latest_point'),successful=summary('last_successful_point'),priced=summary('last_successful_price_point');
 const known=(p:Point)=>p.availability!=='UNKNOWN'&&p.observed_at!==null;
 if(items.length>e.observation_count||items.filter(p=>p.price!==null).length>e.price_count||new Set(items.map(p=>p.observation_id)).size!==items.length||items.some((p,i)=>p.sequence>s.snapshot_sequence||i>0&&(p.sequence<=items[i-1].sequence||!before(items[i-1],p))))return fail();
 if(e.observation_count===0){if(items.length||s.snapshot_sequence!==0||latest||successful||priced||s.next_cursor||s.previous_cursor)return fail();}
 else {
  if(!items.length||!latest||latest.sequence!==s.snapshot_sequence||items.some(p=>!before(p,latest))||successful&&(!known(successful)||!before(successful,latest))||priced&&(!known(priced)||!priced.price||!successful||!before(priced,successful))||(e.price_count===0)!==(priced===null))return fail();
  if(known(latest)&&!samePoint(successful,latest)||latest.price&&!samePoint(priced,latest)||s.previous_cursor===null&&!samePoint(items.at(-1)!,latest))return fail();
  for(const p of items){
   if(known(p)&&(!successful||!before(p,successful))||p.price&&(!priced||!before(p,priced)))return fail();
   for(const summaryPoint of [latest,successful,priced])if(summaryPoint&&(p.sequence===summaryPoint.sequence||p.observation_id===summaryPoint.observation_id)&&!samePoint(p,summaryPoint))return fail();
  }
 }
 for(const p of [...items,...[latest,successful,priced].filter((p):p is Point=>p!==null)])if(p.price&&(!e.lowest||!e.highest||amountUnits(p.price.amount)<amountUnits(e.lowest.amount)||amountUnits(p.price.amount)>amountUnits(e.highest.amount)))return fail();
 if(s.next_cursor===null&&s.previous_cursor===null){
  if(items.length!==e.observation_count||items.filter(p=>p.price!==null).length!==e.price_count)return fail();
  const prices=items.flatMap(p=>p.price?[amountUnits(p.price.amount)]:[]);
  if(prices.length&&(prices.reduce((a,b)=>a<b?a:b)!==amountUnits(e.lowest!.amount)||prices.reduce((a,b)=>a>b?a:b)!==amountUnits(e.highest!.amount)))return fail();
 }else if(items.length>=e.observation_count)return fail();
 return {...expected,...s,items,extrema:e,latest_point:latest,last_successful_point:successful,last_successful_price_point:priced};
}
function pinned(a:CursorPage&NativeContext,b:CursorPage&NativeContext,direction:PageDirection){
 if(!sameContext(a,b)||a.snapshot_sequence!==b.snapshot_sequence||a.snapshot_expires_at!==b.snapshot_expires_at||Date.parse(b.snapshot_expires_at)<=Date.now()||(direction==='older'?a.next_cursor===null:a.previous_cursor===null))return fail();
}
export function replaceHistoryPage(a:NativeHistoryPage,b:NativeHistoryPage,direction:PageDirection):NativeHistoryPage {
 pinned(a,b,direction);
 if(JSON.stringify(a.extrema)!==JSON.stringify(b.extrema)||!samePoint(a.latest_point,b.latest_point)||!samePoint(a.last_successful_point,b.last_successful_point)||!samePoint(a.last_successful_price_point,b.last_successful_price_point)||!a.items.length||!b.items.length)return fail();
 const [older,newer]=direction==='older'?[b,a]:[a,b];
 if(older.items.at(-1)!.sequence>=newer.items[0].sequence||!before(older.items.at(-1)!,newer.items[0])||b.items.some(p=>a.items.some(q=>q.observation_id===p.observation_id)))return fail();
 return b;
}
export function nativeDecisionBrowsePage(value:unknown,subscription:string,expected:NativeContext,now=Date.now()):NativeDecisionBrowsePage {
 const r=obj(value),s=snapshot(r,now),legacy=nativeDecisions({...r,next_sequence:null},subscription,expected);
 if(!legacy.items.length&&(s.next_cursor!==null||s.previous_cursor!==null))return fail();
 return {...expected,...s,subscription_id:subscription,items:legacy.items};
}
export function replaceDecisionPage(a:NativeDecisionBrowsePage,b:NativeDecisionBrowsePage,direction:PageDirection):NativeDecisionBrowsePage {
 pinned(a,b,direction);
 const [older,newer]=direction==='older'?[b,a]:[a,b];
 if(a.subscription_id!==b.subscription_id||!older.items.length||!newer.items.length||older.items.at(-1)!.triggering_sequence>=newer.items[0].triggering_sequence||b.items.some(p=>a.items.some(q=>p.id===q.id)))return fail();
 return b;
}
