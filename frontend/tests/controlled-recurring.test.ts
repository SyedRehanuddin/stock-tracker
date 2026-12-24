import { expect,it,vi } from 'vitest';
import { createPrivateClairClient,ownedLifecycle } from '../src/private-clair/client';
import type { EntryResponse } from '../src/lib/contracts';
import { lifecycleResponse,formatMicroUSD } from '../src/private-clair/recurring-contracts';
const id='11111111-1111-4111-8111-111111111111',grant='22222222-2222-4222-8222-222222222222';
const envelope={subscription_id:id,asin:'B0GQTSHLLR',pin:'700001',provider:'clair',offline_only:true,lifecycle_available:true,live_execution_enabled:false,external_delivery_enabled:false,reason:'OFFLINE_TEST_ONLY',items:[{id:grant,state:'CONSENT_REQUIRED',expires_at:'2026-10-27T12:05:00Z',consented_at:null,revoked_at:null,max_checks:2,admitted_checks:0,interval_seconds:90,max_debit_micro_usd:23000,next_candidate_at:null}]};
const origin=()=> 'https://localhost:8445';const json=(v:unknown)=>new Response(JSON.stringify(v),{headers:{'Content-Type':'application/json'}});

it('reads only bounded offline plans, never live authorizations',async()=>{
 const wire=vi.fn<typeof fetch>(async()=>json(envelope));const result=await createPrivateClairClient(wire,origin).recurring(id);
 expect(result.live_execution_enabled).toBe(false);expect(wire.mock.calls[0][0]).toBe('/api/monitoring-private/subscriptions/'+id+'/recurring');
});
it.each([{live_execution_enabled:true},{offline_only:false},{external_delivery_enabled:true},{provider:'amazon-scraper-api'},{items:Array(6).fill(envelope.items[0])},{lifecycle_available:false}])('rejects privilege/provenance mismatches %j',change=>{
 expect(()=>lifecycleResponse({...envelope,...change},id)).toThrow();
});
it('uses fresh session CSRF for explicit grant consent, never a run endpoint',async()=>{
 const wire=vi.fn<typeof fetch>(async path=>json(String(path).endsWith('/csrf')?{csrf_token:'fixture-proof'}:{grant_id:grant,state:'READY',live_execution_enabled:false}));
 await createPrivateClairClient(wire,origin).recurringConsent(lifecycleResponse(envelope,id),grant,true);
 expect(wire.mock.calls[1][0]).toBe('/api/monitoring-private/subscriptions/'+id+'/recurring/'+grant);
 expect(wire.mock.calls[1][1]).toMatchObject({method:'PUT',credentials:'same-origin',headers:{'X-CSRF-Token':'fixture-proof'},body:'{"enabled":true}'});
});
it('refuses native/development plans before even fetching CSRF',async()=>{
 const wire=vi.fn();const data=lifecycleResponse({...envelope,lifecycle_available:false,reason:'TEST_TARGET_REQUIRED',items:[]},id);
 await expect(createPrivateClairClient(wire,origin).recurringConsent(data,grant,true)).rejects.toThrow();expect(wire).not.toHaveBeenCalled();
});
it('never repeats unconfirmed consent saves',async()=>{
 const wire=vi.fn<typeof fetch>(async path=>String(path).endsWith('/csrf')?json({csrf_token:'fixture-proof'}):new Response('{}',{status:503}));
 await expect(createPrivateClairClient(wire,origin).recurringConsent(lifecycleResponse(envelope,id),grant,true)).rejects.toMatchObject({kind:'uncertain'});expect(wire).toHaveBeenCalledTimes(2);
});
it('formats exact micro-USD caps without floating point or invented balance',()=>{
 expect(formatMicroUSD(11500)).toBe('$0.0115');expect(formatMicroUSD(34500)).toBe('$0.0345');expect(()=>formatMicroUSD(0.1)).toThrow();
});
it.each([{admitted_checks:3},{max_checks:4},{interval_seconds:89},{max_debit_micro_usd:23001},{state:'READY',consented_at:null},{state:'EXHAUSTED',consented_at:'2026-10-27T12:00:00Z',admitted_checks:0},{state:'REVOKED',revoked_at:null}])('rejects malformed plan limits or state %j',change=>{
 expect(()=>lifecycleResponse({...envelope,items:[{...envelope.items[0],...change}]},id)).toThrow();
});
it.each([{asin:'B0DRD8D59Z'},{pin:'110001'}])('isolates the selected immutable context %j',change=>{
 const entry={subscription_id:id,product:{namespace:'amazon-in',product_id:'B0GQTSHLLR',simulated:false,context:{delivery_region:'PIN:700001'}}} as EntryResponse;
 return expect(ownedLifecycle(createPrivateClairClient(async()=>json({...envelope,...change}),origin),entry)).rejects.toThrow();
});
