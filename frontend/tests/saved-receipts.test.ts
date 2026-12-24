import { expect, it, vi } from 'vitest';
import * as native from '../src/private-clair/client';
import { entryResponse } from '../src/lib/dashboard-contracts';
import { deliveryLabel, privateHistoryAddress } from '../src/lib/watchlist';
const sub='11111111-1111-4111-8111-111111111111', stream='22222222-2222-4222-8222-222222222222';
const entry=(region='PIN:700001')=>entryResponse({subscription_id:sub,label:null,created_at:'2026-10-25T10:00:00Z',
  product:{namespace:'amazon-in',product_id:'B0GQTSHLLR',display_name:'Amazon India · B0GQTSHLLR',simulated:false,context:{delivery_region:region,seller_id:null,condition:null}}});
const scope={stream_id:stream,asin:'B0GQTSHLLR',pin:'700001',baseline:'clair-pin-provider-receipt-v1'};
const point=(sequence:number,amount:string|null)=>({observation_id:`33333333-3333-4333-8333-33333333333${sequence}`,sequence,
  availability:amount===null?'UNKNOWN':'AVAILABLE',price:amount===null?null:{amount,currency:'INR'},
  gap_reason:amount===null?'UNKNOWN':null,check_started_at:`2026-10-25T10:0${sequence}:00Z`,
  observed_at:amount===null?null:`2026-10-25T10:0${sequence}:01Z`,check_completed_at:`2026-10-25T10:0${sequence}:02Z`});
const extrema={observation_count:3,price_count:2,lowest:{amount:'4299',currency:'INR'},highest:{amount:'4400',currency:'INR'}};
const page=(items:unknown[],next:number|null)=>({...scope,source_origin:'NATIVE_HTTPS',automatic_monitoring:false,
  notice:'Private saved provider receipts; not continuous monitoring or independently verified source freshness.',items,extrema,snapshot_sequence:3,next_sequence:next});

it('loads the bounded complete snapshot before presenting latest price or tracked extrema',async()=>{
  expect(native).toHaveProperty('ownedNativeSnapshot');
  const wire=vi.fn(async(path:string|URL|Request)=>new Response(JSON.stringify(String(path).endsWith('/streams')
    ?{source_origin:'NATIVE_HTTPS',automatic_monitoring:false,items:[scope]}
    :String(path).includes('after_sequence=2')?page([point(3,'4299')],null):page([point(1,'4400'),point(2,null)],2)),{headers:{'Content-Type':'application/json'}}));
  const data=await native.ownedNativeSnapshot(native.createPrivateClairClient(wire,()=> 'https://localhost:8445'),entry(),new AbortController().signal);
  expect(data?.items.map(p=>p.price?.amount??null)).toEqual(['4400',null,'4299']);
  expect(wire).toHaveBeenCalledTimes(3);
  expect(String(wire.mock.calls[2][0])).toContain('through_sequence=3');
});
it('does not query Clair for an ASA GENERAL subscription',async()=>{
  expect(native).toHaveProperty('ownedNativeSnapshot');
  const wire=vi.fn();
  await expect(native.ownedNativeSnapshot(native.createPrivateClairClient(wire),entry('GENERAL'),new AbortController().signal)).rejects.toThrow();
  expect(wire).not.toHaveBeenCalled();
  expect(deliveryLabel(entry('GENERAL'))).toBe('ASA · General marketplace · Delivery unverified');
});
it('returns a fixed private navigation address without expanding the public API allowlist',()=>{
  expect(privateHistoryAddress(sub,'https://localhost:5175')).toBe('https://localhost:8443/clair-private/#subscription='+sub);
  expect(privateHistoryAddress(sub,'https://example.invalid')).toBeNull();
  expect(privateHistoryAddress(sub,'http://localhost:5175')).toBeNull();
});
it.each([{pin:'110001'},{asin:'B0DRD8D59Z'}])('rejects a discovery context that does not match this owned product: %j',async change=>{
  const wire=vi.fn(async()=>new Response(JSON.stringify({source_origin:'NATIVE_HTTPS',automatic_monitoring:false,items:[{...scope,...change}]}),{headers:{'Content-Type':'application/json'}}));
  await expect(native.ownedNativeSnapshot(native.createPrivateClairClient(wire,()=> 'https://localhost:8445'),entry(),new AbortController().signal)).rejects.toThrow();
  expect(wire).toHaveBeenCalledTimes(1);
});
it('does not turn a final UNKNOWN attempt into the earlier confirmed price',()=>{
  const data=native.nativeHistory({...page([point(1,'4299'),point(2,null)],null),snapshot_sequence:2,
    extrema:{...extrema,observation_count:2,price_count:1,highest:{amount:'4299',currency:'INR'}}},scope);
  const summary=native.receiptSummary(data);
  expect(summary.latest?.price).toBeNull();expect(summary.latest?.availability).toBe('UNKNOWN');
  expect(summary.lastSuccessful?.price?.amount).toBe('4299');
});
it('rejects an older timestamp across snapshot pages instead of reordering evidence',()=>{
  const first=native.nativeHistory(page([point(1,'4400'),point(2,null)],2),scope);
  const next=native.nativeHistory(page([{...point(3,'4299'),check_started_at:'2026-10-25T10:00:00Z',observed_at:'2026-10-25T10:00:01Z',check_completed_at:'2026-10-25T10:00:02Z'}],null),scope);
  expect(()=>native.mergeNative(first,next)).toThrow();
});
it('never presents partial snapshot items as latest evidence',()=>{
  expect(()=>native.receiptSummary(native.nativeHistory(page([point(1,'4400'),point(2,null)],2),scope))).toThrow();
});
it('keeps a brand-new native history empty with null extrema',()=>{
  const empty=native.nativeHistory({...page([],null),snapshot_sequence:0,extrema:{lowest:null,highest:null,observation_count:0,price_count:0}},scope);
  expect(native.receiptSummary(empty)).toEqual({latest:null,lastSuccessful:null});
});
