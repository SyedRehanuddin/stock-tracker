import {expect,it,vi} from 'vitest';
import {nativeLifecycleResponse,lifecycleResponse} from '../src/private-clair/recurring-contracts';
import {createPrivateClairClient,ownedNativeLifecycle} from '../src/private-clair/client';
import type {EntryResponse} from '../src/lib/contracts';
const id='11111111-1111-4111-8111-111111111111',grant='22222222-2222-4222-8222-222222222222';
const envelope={subscription_id:id,asin:'B0GQTSHLLR',pin:'700001',provider:'clair',offline_only:false,
 source_origin:'NATIVE_HTTPS',automatic_monitoring:false,lifecycle_available:true,live_execution_enabled:false,
 external_delivery_enabled:false,reason:'NATIVE_PILOT_ONLY',items:[{id:grant,state:'CONSENT_REQUIRED',
 expires_at:'2026-11-01T12:09:00Z',consented_at:null,revoked_at:null,max_checks:2,admitted_checks:0,
 interval_seconds:300,max_debit_micro_usd:23000,next_candidate_at:null}]};
const origin=()=> 'https://localhost:8445';
const json=(v:unknown)=>new Response(JSON.stringify(v),{headers:{'Content-Type':'application/json'}});
it('uses a fixed private native plan read without enabling execution',async()=>{
 const wire=vi.fn<typeof fetch>(async()=>json(envelope));const data=await createPrivateClairClient(wire,origin).nativeRecurring(id);
 expect(data.offline_only).toBe(false);expect(data.live_execution_enabled).toBe(false);
 expect(wire.mock.calls[0][0]).toBe('/api/monitoring-private/subscriptions/'+id+'/native-recurring');
 expect(()=>lifecycleResponse(envelope,id)).toThrow();
});
it.each([{source_origin:'OFFLINE_FIXTURE'},{offline_only:true},{automatic_monitoring:true},
 {live_execution_enabled:true},{provider:'amazon-scraper-api'},{pin:null},{items:Array(6).fill(envelope.items[0])}])('rejects false native authority or unsupported fields %j',change=>{
 expect(()=>nativeLifecycleResponse({...envelope,...change},id)).toThrow();
});
it('consent uses fresh CSRF, an exact owned grant and never dispatches',async()=>{
 const wire=vi.fn<typeof fetch>(async path=>json(String(path).endsWith('/csrf')?{csrf_token:'synthetic-proof'}:{grant_id:grant,state:'READY',live_execution_enabled:false}));
 await createPrivateClairClient(wire,origin).nativeRecurringConsent(nativeLifecycleResponse(envelope,id),grant,true);
 expect(wire.mock.calls).toHaveLength(2);
 expect(wire.mock.calls[1][0]).toBe('/api/monitoring-private/subscriptions/'+id+'/native-recurring/'+grant);
 expect(wire.mock.calls[1][1]).toMatchObject({method:'PUT',credentials:'same-origin',body:'{"enabled":true}',headers:{'X-CSRF-Token':'synthetic-proof'}});
});
it('rejects foreign contexts and never inherits another PIN plan',async()=>{
 const entry={subscription_id:id,product:{namespace:'amazon-in',product_id:'B0GQTSHLLR',simulated:false,context:{delivery_region:'PIN:110001'}}} as EntryResponse;
 await expect(ownedNativeLifecycle(createPrivateClairClient(async()=>json(envelope),origin),entry)).rejects.toThrow();
});
it('does not replay uncertain native consent',async()=>{
 const wire=vi.fn<typeof fetch>(async path=>String(path).endsWith('/csrf')?json({csrf_token:'synthetic-proof'}):new Response('{}',{status:503}));
 await expect(createPrivateClairClient(wire,origin).nativeRecurringConsent(nativeLifecycleResponse(envelope,id),grant,true)).rejects.toMatchObject({kind:'uncertain'});
 expect(wire.mock.calls).toHaveLength(2);
});
