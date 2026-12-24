import { expect, it } from 'vitest';
import { createBrowserAuthClient } from '../src/lib/browser-auth';
import { preview, scope, subscription } from './tracking-fixtures';
const offline={...scope,origin:'OFFLINE_FIXTURE' as const};
const body={target_price:{amount:'999999999999.999999',currency:'INR' as const},restock_enabled:true};
const receipt={...preview,...body,subscription_id:subscription,stream_id:scope.stream_id,revision:subscription,baseline_sequence:4,origin:'OFFLINE_FIXTURE',delivery_allowed:false};
it('gets fresh CSRF before every exact cookie PUT and never stores/exposes a bearer',async()=>{
 const calls:{path:string;init:RequestInit|undefined}[]=[];
 const c=createBrowserAuthClient({origin:()=> 'https://localhost:5175',transport:async(path,init)=>{calls.push({path:String(path),init});if(String(path).endsWith('/csrf'))return Response.json({csrf_token:'synthetic-proof-'+calls.length});expect(init?.headers).toMatchObject({'X-CSRF-Token':'synthetic-proof-'+(calls.length-1),'Content-Type':'application/json'});expect(init).toMatchObject({method:'PUT',credentials:'same-origin',cache:'no-store',redirect:'error'});expect(JSON.parse(String(init?.body))).toEqual(body);expect(JSON.stringify(init)).not.toContain('Authorization');return Response.json(receipt);}});
 await c.tracking.savePreferences(subscription,offline,body); await c.tracking.savePreferences(subscription,offline,body);
 expect(calls.map(c=>c.init?.method)).toEqual(['GET','PUT','GET','PUT']);
});
it.each([401,403,404,409,413,422,429,503])('sanitizes save HTTP %s without automatic replay',async status=>{
 let puts=0;
 const c=createBrowserAuthClient({origin:()=> 'https://localhost:5175',transport:async path=>{if(String(path).endsWith('/csrf'))return Response.json({csrf_token:'proof'});puts++;return Response.json({detail:'private-marker'},{status,headers:{'Retry-After':'5'}});}});
 await expect(c.tracking.savePreferences(subscription,offline,body)).rejects.not.toThrow('private-marker');expect(puts).toBe(1);
});
it('blocks insecure/nonlocal/cohort writes before CSRF or any request',async()=>{
 for(const origin of ['http://localhost:5175','https://example.com']){let calls=0;const c=createBrowserAuthClient({origin:()=>origin,transport:async()=>{calls++;return Response.json({});}});await expect(c.tracking.savePreferences(subscription,offline,body)).rejects.toThrow();expect(calls).toBe(0);}
});
it('rejects a well-formed receipt that does not confirm the submitted preference',async()=>{
 const c=createBrowserAuthClient({origin:()=> 'https://localhost:5175',transport:async path=>String(path).endsWith('/csrf')?Response.json({csrf_token:'proof'}):Response.json({...receipt,restock_enabled:false})});
 await expect(c.tracking.savePreferences(subscription,offline,body)).rejects.toMatchObject({kind:'uncertain'});
});
