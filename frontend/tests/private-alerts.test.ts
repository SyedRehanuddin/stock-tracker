import { expect,it,vi } from 'vitest';
import { createPrivateClairClient } from '../src/private-clair/client';
import { nativeDecisions,mergeNativeDecisions } from '../src/private-clair/alert-contracts';

const sub='11111111-1111-4111-8111-111111111111',stream='22222222-2222-4222-8222-222222222222';
const context={stream_id:stream,asin:'B0GQTSHLLR',pin:'700001',baseline:'clair-pin-provider-receipt-v1'};
const settings={...context,subscription_id:sub,source_origin:'NATIVE_HTTPS',automatic_monitoring:false,delivery_allowed:false,
 notice:'Private alert eligibility only; monitoring and external delivery remain disabled.',configured:true,
 revision:'33333333-3333-4333-8333-333333333333',baseline_sequence:1,target_price:{amount:'4299.000001',currency:'INR'},restock_enabled:true};
const response=(value:unknown,status=200)=>new Response(JSON.stringify(value),{status,headers:{'Content-Type':'application/json'}});
const origin=()=> 'https://localhost:8445';

it('uses the private native preference contract without relabeling it as an offline preview',async()=>{
 const wire=vi.fn<typeof fetch>(async()=>response(settings)),client=createPrivateClairClient(wire,origin);
 expect(client).toHaveProperty('preferences');
 const value=await client.preferences(sub,context);expect(value.target_price?.amount).toBe('4299.000001');
 expect(wire.mock.calls[0][0]).toBe(`/api/watchlist/${sub}/clair-private/streams/${stream}/alert-preferences`);
});
it('obtains fresh bound CSRF for each one-attempt save and never exposes proof in the receipt',async()=>{
 const wire=vi.fn<typeof fetch>(async(path)=>String(path)==='/api/browser/auth/csrf'?response({csrf_token:'test-proof'}):response(settings));
 const client=createPrivateClairClient(wire,origin),input={target_price:{amount:'4299.000001',currency:'INR' as const},restock_enabled:true};
 const result=await client.savePreferences(sub,context,input);await client.savePreferences(sub,context,input);
 expect(wire).toHaveBeenCalledTimes(4);expect(result).not.toHaveProperty('csrf_token');
 expect(wire.mock.calls[0][1]?.headers).toMatchObject({'X-StockTracker-CSRF':'bootstrap'});
 expect(wire.mock.calls[1][1]).toMatchObject({method:'PUT',credentials:'same-origin',redirect:'error',cache:'no-store',headers:{'X-CSRF-Token':'test-proof'}});
 expect(JSON.parse(String(wire.mock.calls[1][1]?.body))).toEqual(input);
});
it.each([{pin:'110001'},{asin:'B0DRD8D59Z'},{subscription_id:stream},{source_origin:'OFFLINE_FIXTURE'},{delivery_allowed:true},{revision:null}])('rejects foreign, unsafe or malformed settings %j',async change=>{
 const client=createPrivateClairClient(async()=>response({...settings,...change}),origin);
 await expect(client.preferences(sub,context)).rejects.toThrow();
});
it.each(['4,299','1e3','0.0000001','-1','1000000000000.000001'])('rejects invalid exact INR before dispatch %s',async amount=>{
 const wire=vi.fn(),client=createPrivateClairClient(wire,origin);
 await expect(client.savePreferences(sub,context,{target_price:{amount,currency:'INR'},restock_enabled:true})).rejects.toThrow();expect(wire).not.toHaveBeenCalled();
});
it.each([undefined,'USD'])('does not infer INR from missing or foreign currency %s',async currency=>{
 const wire=vi.fn(),client=createPrivateClairClient(wire,origin);
 await expect(client.savePreferences(sub,context,{target_price:{amount:'1',currency:currency as 'INR'},restock_enabled:true})).rejects.toMatchObject({kind:'validation'});
 expect(wire).not.toHaveBeenCalled();
});
it('does not automatically repeat an uncertain PUT',async()=>{
 const wire=vi.fn(async(path:string|URL|Request)=>{if(String(path)==='/api/browser/auth/csrf')return response({csrf_token:'test-proof'});throw new Error('private unsafe diagnostics');});
 const client=createPrivateClairClient(wire,origin);
 await expect(client.savePreferences(sub,context,{target_price:null,restock_enabled:false})).rejects.toMatchObject({kind:'uncertain'});
 expect(wire).toHaveBeenCalledTimes(2);
});
it('reads only native non-deliverable decisions and enforces snapshot identity',async()=>{
 const decision={id:stream,kind:'RESTOCK',triggering_sequence:2,previous_sequence:1,target_price:null,created_at:'2026-10-25T10:00:00Z',origin:'NATIVE_HTTPS',delivery_allowed:false};
 const wire=vi.fn<typeof fetch>(async()=>response({...settings,items:[decision],snapshot_sequence:2,next_sequence:null}));
 const data=await createPrivateClairClient(wire,origin).decisions(sub,context,2,0);
 expect(data.items[0].kind).toBe('RESTOCK');expect(String(wire.mock.calls[0][0])).toContain('through_sequence=2');
 const bad=createPrivateClairClient(async()=>response({...settings,items:[{...decision,origin:'OFFLINE_FIXTURE'}],snapshot_sequence:2,next_sequence:null}),origin);
 await expect(bad.decisions(sub,context)).rejects.toThrow();
});
it('keeps private writes blocked on ordinary HTTP',async()=>{
 const wire=vi.fn();await expect(createPrivateClairClient(wire,()=> 'http://localhost:5173').savePreferences(sub,context,{target_price:null,restock_enabled:false})).rejects.toThrow();expect(wire).not.toHaveBeenCalled();
});
it.each([{origin:'OFFLINE_FIXTURE'},{delivery_allowed:true},{kind:'TARGET_PRICE',previous_sequence:null},{target_price:{amount:'1',currency:'USD'}}])('rejects false decision evidence %j',async change=>{
 const d={id:stream,kind:'TARGET_PRICE',triggering_sequence:2,previous_sequence:1,target_price:{amount:'4299',currency:'INR'},created_at:'2026-10-25T10:00:00Z',origin:'NATIVE_HTTPS',delivery_allowed:false,...change};
 await expect(createPrivateClairClient(async()=>response({...settings,items:[d],snapshot_sequence:2,next_sequence:null}),origin).decisions(sub,context)).rejects.toThrow();
});
it('merges only consecutive pages of the same owner/context/snapshot without duplicates',()=>{
 const d={id:stream,kind:'NO_ALERT',triggering_sequence:1,previous_sequence:null,target_price:null,created_at:'2026-10-25T10:00:00Z',origin:'NATIVE_HTTPS',delivery_allowed:false};
 const first=nativeDecisions({...settings,items:[d],snapshot_sequence:2,next_sequence:1},sub,context);
 const next=nativeDecisions({...settings,items:[{...d,id:sub,triggering_sequence:2}],snapshot_sequence:2,next_sequence:null},sub,context);
 expect(mergeNativeDecisions(first,next).items).toHaveLength(2);
 expect(()=>mergeNativeDecisions(first,{...next,pin:'110001'})).toThrow();
 expect(()=>mergeNativeDecisions(first,{...next,snapshot_sequence:3})).toThrow();
 expect(()=>mergeNativeDecisions(first,{...next,items:[{...next.items[0],id:stream}]})).toThrow();
 expect(()=>mergeNativeDecisions({...first,items:Array.from({length:500},()=>first.items[0])},next)).toThrow();
});
