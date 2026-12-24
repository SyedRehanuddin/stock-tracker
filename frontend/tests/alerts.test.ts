import { expect, it } from 'vitest';
import { alertPath, alertPathAllowed, targetInput, preferencesResponse, decisionsResponse, receiptResponse, mergeDecisions } from '../src/lib/alert-contracts';
import { preview, scope, subscription } from './tracking-fixtures';
const offline = { ...scope, origin: 'OFFLINE_FIXTURE' as const };
const pref = { ...preview, scope: offline, configured: true, target_price: { amount: '999999999999.999999', currency: 'INR' }, restock_enabled: true, baseline_sequence: 4 };
it('allowlists only exact alert GET pages and query-free PUT preferences', () => {
 for (const kind of ['alert-preferences', 'alert-decisions'] as const) expect(alertPathAllowed('GET', alertPath(subscription, offline, kind, 10))).toBe(true);
 const path = alertPath(subscription, offline, 'put'); expect(alertPathAllowed('PUT', path)).toBe(true);
 for (const method of ['POST','PATCH','DELETE','GET']) expect(alertPathAllowed(method, path)).toBe(false);
 for (const suffix of ['?origin=OFFLINE_FIXTURE','?tracking_preview=true','/extra','#x']) expect(alertPathAllowed('PUT', path + suffix)).toBe(false);
});
it.each(['0','100.250001','1000000000000.000000'])('keeps exact target %s', amount => expect(targetInput(true,amount,true).target_price?.amount).toBe(amount));
it.each(['-1','1e2',' 1','01','.1','NaN','1000000000000.000001','1.0000001',''])('rejects invalid target %s', amount => expect(() => targetInput(true,amount,false)).toThrow());
it('disables explicitly without validating unused draft text', () => expect(targetInput(false,'bad',false)).toEqual({ target_price:null, restock_enabled:false }));
it('validates preferences, receipts and explicit non-live flags', () => {
 expect(preferencesResponse(pref,offline).target_price?.amount).toBe('999999999999.999999');
 for (const patch of [{live_verified:true},{configured:false},{scope:{...offline,pin:'700001'}}]) expect(()=>preferencesResponse({...pref,...patch},offline)).toThrow();
 const receipt={...preview,subscription_id:subscription,stream_id:offline.stream_id,revision:subscription,target_price:pref.target_price,restock_enabled:true,baseline_sequence:4,origin:'OFFLINE_FIXTURE',delivery_allowed:false};
 expect(receiptResponse(receipt,subscription,offline).revision).toBe(subscription);
 for (const patch of [{delivery_allowed:true},{stream_id:subscription},{origin:'LIVE'},{target_price:{amount:10,currency:'INR'}}]) expect(()=>receiptResponse({...receipt,...patch},subscription,offline)).toThrow();
});
const decision=(n:number,kind='NO_ALERT')=>({id:`33333333-3333-4333-8333-${String(n).padStart(12,'0')}`,kind,triggering_sequence:n,previous_sequence:n-1,target_price:{amount:'100',currency:'INR'},created_at:'2026-10-20T00:00:00Z',origin:'OFFLINE_FIXTURE',delivery_allowed:false});
it('retains four offline outcomes and rejects delivery claims',()=>{
 const page={...preview,scope:offline,items:['TARGET_PRICE','RESTOCK','ALREADY_MET','NO_ALERT'].map((k,i)=>decision(i+2,k)),snapshot_sequence:5,next_sequence:null};
 expect(decisionsResponse(page,offline).items.map(d=>d.kind)).toEqual(['TARGET_PRICE','RESTOCK','ALREADY_MET','NO_ALERT']);
 for(const patch of [{delivery_allowed:true},{kind:'DELIVERED'},{previous_sequence:0},{origin:'LIVE'}]) expect(()=>decisionsResponse({...page,items:[{...decision(2,'RESTOCK'),...patch}]},offline)).toThrow();
 expect(()=>decisionsResponse({...page,scope:{...offline,baseline_version:'other'}},offline)).toThrow();
});
it('pins decision pages and rejects replay',()=>{
 const first=decisionsResponse({...preview,scope:offline,items:[decision(2)],snapshot_sequence:5,next_sequence:2},offline);
 const next=decisionsResponse({...preview,scope:offline,items:[decision(5)],snapshot_sequence:5,next_sequence:null},offline);
 expect(mergeDecisions(first,next).items).toHaveLength(2);
 expect(()=>mergeDecisions(first,{...next,snapshot_sequence:6})).toThrow();
 expect(()=>mergeDecisions(first,{...next,items:first.items})).toThrow();
});
it('only actual retry delays create a cooldown',async()=>{
 const {retryDeadline}=await import('../src/lib/alert-contracts');
 expect(retryDeadline([{occurredAt:1000},null])).toBe(0);
 expect(retryDeadline([{occurredAt:1000,retryAfterSeconds:5}])).toBe(6000);
});
