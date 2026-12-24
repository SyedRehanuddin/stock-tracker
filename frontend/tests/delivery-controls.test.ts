import { describe,expect,it,vi } from 'vitest';
import { createPrivateClairClient } from '../src/private-clair/client';
import { deliveryResponse,deliveryStateLabels } from '../src/private-clair/delivery-contracts';
import { privateEntryDenied } from '../dev/clair-isolation';

const id='11111111-1111-4111-8111-111111111111';
const revision='22222222-2222-4222-8222-222222222222';
const preferences={email_enabled:true,telegram_enabled:false,revision};
const channel={preference_enabled:true,recipient_verified:true,recipient_consented:true,authorization_present:true,provenance:'TEST_ONLY',reason:'TEST_READY'};
const row={id,kind:'RESTOCK',channel:'EMAIL',state:'PENDING',attempt_count:0,created_at:'2026-10-28T10:00:00Z',available_at:'2026-10-28T10:01:00Z',terminal_reason:null,origin:'OFFLINE_FIXTURE',product:{asin:'B0GQTSHLLR',pin:'700001',provider:'clair'},check_completed_at:'2026-10-28T09:59:00Z',price:{amount:'1234.567890',currency:'INR'},can_cancel:true};
const envelope={offline_only:true,external_delivery_enabled:false,real_delivery_authorized:false,preferences,channels:{EMAIL:channel,TELEGRAM:{...channel,preference_enabled:false,recipient_verified:false,recipient_consented:false,authorization_present:false,provenance:'NONE',reason:'CHANNEL_DISABLED'}},items:[row],history_limit:20,has_more:false};
const origin=()=> 'https://localhost:8445';
const json=(value:unknown,status=200)=>new Response(JSON.stringify(value),{status,headers:{'Content-Type':'application/json'}});

describe('offline delivery evidence',()=>{
 it('reads a fixed private path with secure cookies and preserves exact INR',async()=>{
  const wire=vi.fn<typeof fetch>(async()=>json(envelope));
  const data=await createPrivateClairClient(wire,origin).delivery();
  expect(data.items[0].price).toEqual({amount:'1234.567890',currency:'INR'});
  expect(data.real_delivery_authorized).toBe(false);
  expect(wire.mock.calls[0][0]).toBe('/api/notification-private');
  expect(wire.mock.calls[0][1]).toMatchObject({method:'GET',credentials:'same-origin',redirect:'error',cache:'no-store'});
  expect(wire.mock.calls[0][1]?.headers).not.toHaveProperty('Authorization');
 });
 it('does not substitute demo jobs or recipient proof for a new account',()=>{
  const off={preference_enabled:false,recipient_verified:false,recipient_consented:false,authorization_present:false,provenance:'NONE',reason:'CHANNEL_DISABLED'};
  expect(deliveryResponse({...envelope,preferences:{email_enabled:false,telegram_enabled:false,revision:null},channels:{EMAIL:off,TELEGRAM:off},items:[]})).toMatchObject({items:[],preferences:{revision:null}});
 });
 it.each([{offline_only:false},{external_delivery_enabled:true},{real_delivery_authorized:true},{history_limit:21},{has_more:'false'},{items:Array(21).fill(row)},{items:[row,row]},{preferences:{...preferences,email_enabled:1}}])('rejects unsafe flags or unbounded history %j',change=>{
  expect(()=>deliveryResponse({...envelope,...change})).toThrow();
 });
 it.each([{state:'DELIVERED'},{state:'TEST_ACCEPTED',terminal_reason:null,can_cancel:false},{attempt_count:4},{channel:'TELEGRAM',attempt_count:2},{can_cancel:'true'},{origin:'NATIVE'},{product:{asin:'B0GQTSHLLR',pin:null,provider:'clair'}},{product:{asin:'B0GQTSHLLR',pin:'700001',provider:'amazon-scraper-api'}},{price:{amount:1234,currency:'INR'}},{price:{amount:'1e3',currency:'INR'}},{price:{amount:'1.0000001',currency:'INR'}},{price:{amount:'5',currency:'USD'}},{check_completed_at:'yesterday'},{state:'CANCELED',terminal_reason:'AUTHORIZATION_REVOKED',can_cancel:true}])('rejects malformed context or misleading delivery state %j',change=>{
  expect(()=>deliveryResponse({...envelope,items:[{...row,...change}]})).toThrow();
 });
 it('separates general ASA and mock provenance without inventing a PIN or USD conversion',()=>{
  const general={...row,product:{asin:'B0GQTSHLLR',pin:null,provider:'amazon-scraper-api'}};
  expect(deliveryResponse({...envelope,items:[general]}).items[0].product.pin).toBeNull();
  const mock={...row,origin:'MOCK',product:{asin:null,pin:null,provider:'mock-stock'},check_completed_at:null,price:null};
  expect(deliveryResponse({...envelope,items:[mock]}).items[0]).toMatchObject({price:null,product:{asin:null,pin:null}});
  expect(()=>deliveryResponse({...envelope,items:[{...mock,product:row.product}]})).toThrow();
 });
 it.each([{recipient_verified:false},{recipient_consented:false},{authorization_present:false},{provenance:'NONE'},{preference_enabled:false}])('rejects fake readiness missing a separate gate %j',change=>{
  expect(()=>deliveryResponse({...envelope,channels:{...envelope.channels,EMAIL:{...channel,...change}}})).toThrow();
 });
 it('keeps fake acceptance explicitly separate from sent status',()=>{
  const value=deliveryResponse({...envelope,items:[{...row,state:'TEST_ACCEPTED',attempt_count:1,terminal_reason:'LOCAL_TEST_ACCEPTED',can_cancel:false}]});
  expect(deliveryStateLabels[value.items[0].state]).toBe('Accepted by fake transport · Not sent');
 });
 it.each([
  {kind:['RESTOCK']},
  {channel:['EMAIL']},
  {origin:['OFFLINE_FIXTURE']},
  {product:{asin:'B0GQTSHLLR',pin:null,provider:['amazon-scraper-api']}},
  {state:'FAILED',terminal_reason:['AMBIGUOUS'],can_cancel:false},
 ])('rejects array values masquerading as scalar history enums %j',change=>{
  expect(()=>deliveryResponse({...envelope,items:[{...row,...change}]})).toThrow();
 });
 it('rejects an array masquerading as channel proof provenance',()=>{
  expect(()=>deliveryResponse({...envelope,channels:{...envelope.channels,EMAIL:{...channel,provenance:['TEST_ONLY'],reason:'REAL_DELIVERY_DISABLED'}}})).toThrow();
 });
 it('rejects malformed API evidence with a typed client error',async()=>{
  await expect(createPrivateClairClient(async()=>json({...envelope,offline_only:false}),origin).delivery()).rejects.toMatchObject({kind:'invalid-response'});
 });
});

describe('explicit private delivery changes',()=>{
 it('saves only exact tracking channel consent with fresh CSRF for each action',async()=>{
  const wire=vi.fn<typeof fetch>(async path=>json(String(path).endsWith('/csrf')?{csrf_token:'fixture-proof'}:{offline_only:true,external_delivery_enabled:false,preferences}));
  const client=createPrivateClairClient(wire,origin);
  await client.saveDeliveryPreferences({email_enabled:true,telegram_enabled:false});
  await client.saveDeliveryPreferences({email_enabled:true,telegram_enabled:false});
  expect(wire.mock.calls.map(c=>c[0])).toEqual(['/api/browser/auth/csrf','/api/notification-private/preferences','/api/browser/auth/csrf','/api/notification-private/preferences']);
  expect(wire.mock.calls[1][1]).toMatchObject({method:'PUT',credentials:'same-origin',headers:{'X-CSRF-Token':'fixture-proof'},body:'{"email_enabled":true,"telegram_enabled":false}'});
 });
 it('cancels only an existing cancellable offline row with a fixed explicit POST body',async()=>{
  const wire=vi.fn<typeof fetch>(async path=>json(String(path).endsWith('/csrf')?{csrf_token:'fixture-proof'}:{offline_only:true,external_delivery_enabled:false,id,state:'CANCELED'}));
  await createPrivateClairClient(wire,origin).cancelDelivery(deliveryResponse(envelope),id);
  expect(wire.mock.calls[1][0]).toBe('/api/notification-private/'+id+'/cancel');
  expect(wire.mock.calls[1][1]).toMatchObject({method:'POST',body:'{"cancel":true}',headers:{'X-CSRF-Token':'fixture-proof'}});
 });
 it('refuses missing/terminal rows and extra preference keys before fetching CSRF',async()=>{
  const wire=vi.fn<typeof fetch>();const client=createPrivateClairClient(wire,origin);
  await expect(client.cancelDelivery(deliveryResponse({...envelope,items:[]}),id)).rejects.toMatchObject({kind:'blocked'});
  await expect(client.cancelDelivery(deliveryResponse({...envelope,items:[{...row,can_cancel:false}]}),id)).rejects.toMatchObject({kind:'blocked'});
  await expect(client.saveDeliveryPreferences({...preferences})).rejects.toMatchObject({kind:'validation'});
  expect(wire).not.toHaveBeenCalled();
 });
 it.each([['http://localhost:8445'],['https://example.com'],['http://127.0.0.1:5176']])('blocks private requests outside trusted loopback HTTPS %s',async value=>{
  const wire=vi.fn<typeof fetch>();await expect(createPrivateClairClient(wire,()=>value).delivery()).rejects.toMatchObject({kind:'blocked'});expect(wire).not.toHaveBeenCalled();
 });
 it.each([[401,'session-expired'],[403,'csrf'],[404,'not-found'],[409,'conflict'],[503,'uncertain']])('does not retry a %s write or expose server details',async(status,kind)=>{
  const wire=vi.fn<typeof fetch>(async path=>String(path).endsWith('/csrf')?json({csrf_token:'fixture-proof'}):json({detail:'secret-marker'},Number(status)));
  await expect(createPrivateClairClient(wire,origin).saveDeliveryPreferences({email_enabled:true,telegram_enabled:false})).rejects.toMatchObject({kind});
  expect(wire).toHaveBeenCalledTimes(2);
 });
 it('requires manual reload after a mismatched write receipt',async()=>{
  const wire=vi.fn<typeof fetch>(async path=>json(String(path).endsWith('/csrf')?{csrf_token:'fixture-proof'}:{offline_only:true,external_delivery_enabled:false,preferences:{...preferences,email_enabled:false}}));
  await expect(createPrivateClairClient(wire,origin).saveDeliveryPreferences({email_enabled:true,telegram_enabled:false})).rejects.toMatchObject({kind:'uncertain'});expect(wire).toHaveBeenCalledTimes(2);
 });
 it('does not begin a write after session verification aborts its CSRF bootstrap',async()=>{
  const controller=new AbortController();
  const wire=vi.fn<typeof fetch>(async path=>{if(String(path).endsWith('/csrf')){controller.abort();return json({csrf_token:'fixture-proof'});}return json({offline_only:true,external_delivery_enabled:false,preferences});});
  await expect(createPrivateClairClient(wire,origin).saveDeliveryPreferences({email_enabled:true,telegram_enabled:false},controller.signal)).rejects.toMatchObject({kind:'uncertain'});
  expect(wire).toHaveBeenCalledTimes(1);
 });
 it('treats an array cancellation state as an unconfirmed write receipt',async()=>{
  const wire=vi.fn<typeof fetch>(async path=>json(String(path).endsWith('/csrf')?{csrf_token:'fixture-proof'}:{offline_only:true,external_delivery_enabled:false,id,state:['CANCELED']}));
  await expect(createPrivateClairClient(wire,origin).cancelDelivery(deliveryResponse(envelope),id)).rejects.toMatchObject({kind:'uncertain'});
  expect(wire).toHaveBeenCalledTimes(2);
 });
});

it.each(['/api/notification-private','/api/notification-private/preferences','/api/notification-private/'+id+'/cancel','/%61pi/notification%2dprivate','/api%252fnotification-private%252fpreferences','/API/NOTIFICATION-PRIVATE','/api\\notification-private'])('denies the entire private delivery prefix in normal Vite: %s',path=>{
 expect(privateEntryDenied(path)).toBe(true);
});
