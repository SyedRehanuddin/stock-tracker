import { expect,it,vi } from 'vitest';
import { createPrivateClairClient,ownedReadiness } from '../src/private-clair/client';
import type { EntryResponse } from '../src/lib/contracts';
import { privateEntryDenied } from '../dev/clair-isolation';
import { preferenceChanges,type OwnerSettings } from '../src/private-clair/monitoring-contracts';
const id='11111111-1111-4111-8111-111111111111';
const ready={subscription_id:id,provider:'clair',asin:'B0GQTSHLLR',pin:'700001',observed_at:'2026-10-27T10:00:00Z',subscription_status:'PAUSED',account_requests_allowed:true,settings_configured:false,interval_seconds:900,interval_editable:true,saved_due_at:'2026-10-25T10:00:00Z',last_attempt_at:'2026-10-25T10:00:00Z',last_successful_at:'2026-10-25T10:00:00Z',provider_error:false,budget_status:'BLOCKED',emergency_stop:true,reasons:['RECURRING_DISABLED','AUTHORIZATION_REQUIRED','MONITORING_PAUSED','EMERGENCY_STOP','BUDGET_BLOCKED'],execution_enabled:false,external_delivery_enabled:false,next_eligible_at:null};
const settings={paused:false,notifications_enabled:true,email_enabled:true,telegram_enabled:false,notification_mode:'CHANGE_ONLY',default_check_interval_seconds:900,capabilities:{event_types:['RESTOCK'],writable_notification_modes:['CHANGE_ONLY'],every_check_supported:false,external_delivery_enabled:false,interval_min_seconds:60,interval_max_seconds:2147483647,default_interval_scope:'NEW_SUBSCRIPTIONS'}};
const origin=()=> 'https://localhost:8445';const response=(data:unknown)=>new Response(JSON.stringify(data),{headers:{'Content-Type':'application/json'}});

it('preserves a readable legacy interval when only account or channel intent changes',()=>{
 const legacy={...settings,default_check_interval_seconds:1} as OwnerSettings;
 expect(preferenceChanges(legacy,{...legacy,paused:true},'1')).toEqual({paused:true});
 expect(preferenceChanges(legacy,{...legacy,email_enabled:false},'1')).toEqual({email_enabled:false});
});
it('validates only newly edited default intervals and never coerces unsafe input',()=>{
 const legacy={...settings,default_check_interval_seconds:1} as OwnerSettings;
 expect(()=>preferenceChanges(legacy,legacy,'59')).toThrow();
 expect(preferenceChanges(legacy,legacy,'900')).toEqual({default_check_interval_seconds:900});
});

it('loads readiness as a blocked observation of gates, never an execution permission',async()=>{
 const wire=vi.fn<typeof fetch>(async()=>response(ready)),client=createPrivateClairClient(wire,origin);
 expect(client).toHaveProperty('readiness');expect((await client.readiness(id)).next_eligible_at).toBeNull();expect(String(wire.mock.calls[0][0])).toBe('/api/monitoring-private/subscriptions/'+id);
});
it.each([{asin:'B0DRD8D59Z'},{pin:'110001'},{provider:'amazon-scraper-api',pin:null,interval_editable:false,reasons:['RECURRING_DISABLED','AUTHORIZATION_REQUIRED','MONITORING_PAUSED','ASA_LIVE_BLOCKED','BUDGET_BLOCKED']}])('rejects owner selection context changes %j',async changes=>{
 const entry={subscription_id:id,product:{namespace:'amazon-in',product_id:ready.asin,simulated:false,context:{delivery_region:'PIN:700001'}}} as EntryResponse;
 await expect(ownedReadiness(createPrivateClairClient(async()=>response({...ready,...changes}),origin),entry)).rejects.toThrow();
});
it.each([{execution_enabled:true},{external_delivery_enabled:true},{next_eligible_at:'2026-10-28T10:00:00Z'},{subscription_id:'22222222-2222-4222-8222-222222222222'},{provider:'clair',pin:null},{provider:'amazon-scraper-api',pin:'700001'},{reasons:['OK_TO_DISPATCH']}])('refuses unsafe readiness contracts %j',async change=>{
 await expect(createPrivateClairClient(async()=>response({...ready,...change}),origin).readiness(id)).rejects.toThrow();
});
it('saves only changed account preferences through fresh cookie-bound CSRF and PATCH',async()=>{
 const wire=vi.fn<typeof fetch>(async path=>response(String(path)==='/api/browser/auth/csrf'?{csrf_token:'test-proof'}:{...settings,paused:true,email_enabled:false}));
 const value=await createPrivateClairClient(wire,origin).saveSettings({paused:true,email_enabled:false});expect(value.paused).toBe(true);
 expect(wire.mock.calls[1][0]).toBe('/api/settings');expect(wire.mock.calls[1][1]).toMatchObject({method:'PATCH',credentials:'same-origin',headers:{'X-CSRF-Token':'test-proof'}});
 expect(JSON.parse(String(wire.mock.calls[1][1]?.body))).toEqual({paused:true,email_enabled:false});
});
it('treats an unconfirmed server save as uncertain and requires manual reload without retry',async()=>{
 const wire=vi.fn<typeof fetch>(async path=>String(path)==='/api/browser/auth/csrf'?response({csrf_token:'test-proof'}):new Response(JSON.stringify({detail:'private-marker'}),{status:503,headers:{'Content-Type':'application/json'}}));
 await expect(createPrivateClairClient(wire,origin).saveSettings({paused:true})).rejects.toMatchObject({kind:'uncertain',message:expect.stringContaining('Reload')});
 expect(wire).toHaveBeenCalledTimes(2);
});
it.each([{}, {paused:'false'},{provider_approved:true},{default_check_interval_seconds:59},{default_check_interval_seconds:2147483648}])('rejects invalid or privileged settings before requests %j',async body=>{
 const wire=vi.fn();await expect(createPrivateClairClient(wire,origin).saveSettings(body as never)).rejects.toThrow();expect(wire).not.toHaveBeenCalled();
});
it('updates a desired Clair frequency without accepting a resume or new due time',async()=>{
 const wire=vi.fn<typeof fetch>(async path=>response(String(path)==='/api/browser/auth/csrf'?{csrf_token:'test-proof'}:{subscription_id:id,status:'PAUSED',paused:true,interval_seconds:1800,next_check_at:ready.saved_due_at}));
 const client=createPrivateClairClient(wire,origin),data=await client.readiness(id).catch(()=>null);expect(data).toBeNull();wire.mockClear();
 await client.saveFrequency(ready as never,1800);expect(wire.mock.calls[1][0]).toBe('/api/monitoring-private/subscriptions/'+id+'/interval');expect(JSON.parse(String(wire.mock.calls[1][1]?.body))).toEqual({interval_seconds:1800});
});
it('will not edit ASA frequency or call an insecure origin',async()=>{
 const wire=vi.fn();await expect(createPrivateClairClient(wire,origin).saveFrequency({...ready,provider:'amazon-scraper-api',pin:null,interval_editable:false} as never,900)).rejects.toThrow();
 await expect(createPrivateClairClient(wire,()=> 'http://localhost:8445').readiness(id)).rejects.toThrow();expect(wire).not.toHaveBeenCalled();
});
it('cannot mistake external delivery data for internal mock history',async()=>{
 const wire=async()=>response({items:[{id,event_id:id,product_id:id,channel:'EMAIL',state:'DELIVERED',created_at:ready.observed_at,eligible_now:true}]});
 await expect(createPrivateClairClient(wire,origin).notifications()).rejects.toThrow();
});
it.each(['/api/monitoring-private/simulation','/api/%6donitoring-private/subscriptions/'+id])('ordinary Vite refuses readiness path %s',path=>expect(privateEntryDenied(path)).toBe(true));
