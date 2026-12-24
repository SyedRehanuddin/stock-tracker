import {describe,expect,it,vi} from 'vitest';
import {nativeHistoryPage,replaceHistoryPage,nativeDecisionBrowsePage,replaceDecisionPage} from '../src/private-clair/history-pages';
import {createPrivateClairClient,ownedNativeFirstPage} from '../src/private-clair/client';
import {pricePage,decisionPage,savedPoint,scope,sub} from './private-page-fixtures';
import {formatINR} from '../src/lib/tracking';
import {trackingPathAllowed} from '../src/lib/tracking-paths';
import {watchlistPathAllowed} from '../src/lib/watchlist-paths';
import {privateEntryDenied} from '../dev/clair-isolation';
const response=(value:unknown,status=200)=>new Response(JSON.stringify(value),{status,headers:{'Content-Type':'application/json'}});
const origin=()=> 'https://localhost:8445';
describe('bounded private snapshot browsing',()=>{
 it.each([501,1000,5000])('accepts full snapshot %i with at most 100 loaded and independent exact summaries',count=>{
  const data=nativeHistoryPage(pricePage(count),scope);expect(data.items).toHaveLength(100);expect(data.extrema.observation_count).toBe(count);
  expect(formatINR(data.extrema.lowest)).toBe('₹1.000001');expect(data.latest_point?.price).toBeNull();expect(data.last_successful_price_point?.price?.amount).toBe('4299.000001');
 });
 it.each([
  {items:Array.from({length:101},(_,i)=>savedPoint(i+1))},{source_origin:'OFFLINE_FIXTURE'},{pin:'110001'},{snapshot_sequence:5001},{snapshot_expires_at:'bad'},
  {snapshot_expires_at:new Date(0).toISOString()},{next_cursor:'bad+/='},{next_cursor:'a'.repeat(4097)},{previous_cursor:undefined},{latest_point:undefined},
  {snapshot_expires_at:'2099-01-01T00:00:00Z'},
  {last_successful_point:{...savedPoint(4999),observation_id:'55555555-5555-4555-8555-555555555555'}},
  {latest_point:{...savedPoint(5000,null),price:undefined,observed_at:undefined}},
  {last_successful_point:savedPoint(5000,null)},{last_successful_price_point:savedPoint(5000,null)},
  {last_successful_price_point:savedPoint(5001)},{last_successful_point:null},
  {items:[savedPoint(4999),savedPoint(4999),savedPoint(5000,null)]},
  {items:[savedPoint(4999),savedPoint(4998),savedPoint(5000,null)]},
  {items:[savedPoint(4999,'0.000001'),savedPoint(5000,null)]},
  {items:[{...savedPoint(4901),availability:['AVAILABLE']},savedPoint(5000,null)]},
  {items:[{...savedPoint(4901,null),availability:'UNAVAILABLE',observed_at:savedPoint(4901).observed_at,gap_reason:['MISSING_PRICE']},savedPoint(5000,null)]},
  {extrema:{lowest:{amount:'1',currency:'INR'},highest:{amount:'9999',currency:'INR'},observation_count:10,price_count:9}},
 ])('rejects malformed, foreign or inconsistent history %j',change=>expect(()=>nativeHistoryPage({...pricePage(),...change},scope)).toThrow());
 it('replaces older/newer pages without accumulating points and pins summaries',()=>{
  const first=nativeHistoryPage(pricePage(),scope),older=nativeHistoryPage({...pricePage(5000,4801,4900),snapshot_expires_at:first.snapshot_expires_at},scope);
  expect(replaceHistoryPage(first,older,'older').items).toHaveLength(100);expect(replaceHistoryPage(older,first,'newer')).toBe(first);
  for(const changed of [{...older,snapshot_expires_at:new Date(Date.now()+1000).toISOString()},{...older,snapshot_sequence:5001},{...older,extrema:{...older.extrema,price_count:4000}},{...older,latest_point:savedPoint(5000)},{...older,items:first.items}])expect(()=>replaceHistoryPage(first,changed,'older')).toThrow();
 });
 it('accepts an empty snapshot without invented prices',()=>{
  const value={...pricePage(),items:[],extrema:{lowest:null,highest:null,observation_count:0,price_count:0},snapshot_sequence:0,latest_point:null,last_successful_point:null,last_successful_price_point:null,next_cursor:null,previous_cursor:null};
  expect(nativeHistoryPage(value,scope).items).toEqual([]);
 });
 it('keeps an all-unknown snapshot empty of comparable prices',()=>{
  const p=savedPoint(1,null),value={...pricePage(),items:[p],extrema:{lowest:null,highest:null,observation_count:1,price_count:0},snapshot_sequence:1,latest_point:p,last_successful_point:null,last_successful_price_point:null,next_cursor:null,previous_cursor:null};
  expect(nativeHistoryPage(value,scope).last_successful_price_point).toBeNull();
 });
 it('validates and replaces only bounded native non-deliverable decisions',()=>{
  const first=nativeDecisionBrowsePage(decisionPage(),sub,scope),older=nativeDecisionBrowsePage({...decisionPage(4801,4900),snapshot_expires_at:first.snapshot_expires_at},sub,scope);
  expect(replaceDecisionPage(first,older,'older').items).toHaveLength(100);
  for(const change of [{source_origin:'OFFLINE_FIXTURE'},{items:[{...decisionPage().items[0],delivery_allowed:true}]},{next_cursor:'bad?'},{items:Array.from({length:101},()=>decisionPage().items[0])}])expect(()=>nativeDecisionBrowsePage({...decisionPage(),...change},sub,scope)).toThrow();
  expect(()=>replaceDecisionPage(first,{...older,snapshot_expires_at:new Date(0).toISOString()},'older')).toThrow();
  expect(()=>replaceDecisionPage(first,{...older,items:first.items},'older')).toThrow();
 });
 it('uses new opaque paths with same-origin secure requests and no public proxy access',async()=>{
  const wire=vi.fn<typeof fetch>(async()=>response(pricePage())),client=createPrivateClairClient(wire,origin);
  await client.historyPage(sub,scope,'older_4901');const path=String(wire.mock.calls[0][0]);
  expect(path).toBe(`/api/watchlist/${sub}/clair-private/history-pages?stream_id=${scope.stream_id}&limit=100&cursor=older_4901`);
  expect(wire.mock.calls[0][1]).toMatchObject({credentials:'same-origin',cache:'no-store',redirect:'error',headers:{Accept:'application/json'}});
  expect(wire.mock.calls[0][1]?.headers).not.toHaveProperty('Authorization');expect(trackingPathAllowed('GET',path)).toBe(false);expect(watchlistPathAllowed('GET',path)).toBe(false);expect(privateEntryDenied(path)).toBe(true);
 });
 it('discovers once then reads one newest page with no automatic history walk',async()=>{
  const wire=vi.fn<typeof fetch>(async path=>response(String(path).endsWith('/streams')?{source_origin:'NATIVE_HTTPS',automatic_monitoring:false,items:[scope]}:pricePage()));
  const entry={subscription_id:sub,label:null,created_at:'2026-10-25T00:00:00Z',product:{namespace:'amazon-in' as const,product_id:scope.asin,display_name:'Amazon India',simulated:false as const,context:{seller_id:null,condition:null,delivery_region:'PIN:'+scope.pin}}};
  const page=await ownedNativeFirstPage(createPrivateClairClient(wire,origin),entry,new AbortController().signal);expect(page?.items).toHaveLength(100);expect(wire).toHaveBeenCalledTimes(2);
 });
 it.each([401,422,503])('fails once on %i without automatic retry',async status=>{
  const wire=vi.fn<typeof fetch>(async()=>response({},status));const promise=createPrivateClairClient(wire,origin).historyPage(sub,scope,'opaque');
  await expect(promise).rejects.toMatchObject({kind:status===401?'session-expired':status===422?'validation':'unavailable'});
  if(status===422)await expect(promise).rejects.toThrow(/snapshot.*expired|expired.*snapshot/i);expect(wire).toHaveBeenCalledTimes(1);
 });
 it('blocks malformed cursors and insecure origins before transport',async()=>{
  const wire=vi.fn();await expect(createPrivateClairClient(wire,origin).historyPage(sub,scope,'bad+/')).rejects.toThrow();
  await expect(createPrivateClairClient(wire,()=> 'http://localhost:5176').historyPage(sub,scope)).rejects.toThrow();expect(wire).not.toHaveBeenCalled();
 });
 it('requires newest-first responses on fresh history and decision reads',async()=>{
  const wire=vi.fn<typeof fetch>(async()=>response(pricePage(5000,4801,4900)));
  await expect(createPrivateClairClient(wire,origin).historyPage(sub,scope)).rejects.toThrow();
  const decisions=vi.fn<typeof fetch>(async()=>response(decisionPage(4801,4900)));
  await expect(createPrivateClairClient(decisions,origin).decisionPage(sub,scope)).rejects.toThrow();
 });
 it('rejects null cursor inputs before dispatch rather than stringifying them',async()=>{
  const wire=vi.fn();await expect(createPrivateClairClient(wire,origin).historyPage(sub,scope,null as unknown as string)).rejects.toThrow();expect(wire).not.toHaveBeenCalled();
 });
 it('reads native decision pages without legacy sequence parameters',async()=>{
  const wire=vi.fn<typeof fetch>(async()=>response(decisionPage()));await createPrivateClairClient(wire,origin).decisionPage(sub,scope,'older_4901');
  expect(wire.mock.calls[0][0]).toBe(`/api/watchlist/${sub}/clair-private/streams/${scope.stream_id}/alert-decision-pages?limit=100&cursor=older_4901`);
 });
 it('rejects an oversized new browsing response',async()=>{
  const wire=vi.fn<typeof fetch>(async()=>new Response('x'.repeat(128*1024+1),{headers:{'Content-Type':'application/json'}}));
  await expect(createPrivateClairClient(wire,origin).historyPage(sub,scope)).rejects.toThrow();expect(wire).toHaveBeenCalledTimes(1);
 });
});
