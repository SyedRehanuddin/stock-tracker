import {expect,it,vi} from 'vitest';
import {createBrowserAuthClient} from '../src/lib/browser-auth';
import {trackingChanges,trackingPatchInput} from '../src/lib/watchlist-contracts';
import type {ManagedEntry} from '../src/lib/watchlist';
const id='11111111-1111-4111-8111-111111111111',owner='22222222-2222-4222-8222-222222222222';
const tracking={subscription_id:id,status:'ACTIVE' as const,paused:false,interval_seconds:900,next_check_at:'2026-11-03T00:00:00Z'};
const entry:ManagedEntry={subscription_id:id,label:null,created_at:'2026-11-03T00:00:00Z',tracking,
 product:{namespace:'mock',product_id:'SIM-ORBIT-MOUSE',display_name:'[SIMULATED] Orbit Gaming Mouse',simulated:true,
 context:{seller_id:null,delivery_region:null,condition:null}}};
function wire(change:Record<string,unknown>={},status=200,receipt:Record<string,unknown>={}){
 const calls:{path:string;method:string;body:unknown}[]=[];
 const transport=vi.fn<typeof fetch>(async(input,init)=>{
  const path=String(input),method=init?.method??'GET';calls.push({path,method,body:init?.body?JSON.parse(String(init.body)):null});
  if(path.endsWith('/csrf'))return Response.json({csrf_token:'synthetic-proof'});
  if(path==='/api/auth/me')return Response.json({id:owner,email:'owner@example.com',role:'MEMBER',status:'ACTIVE',created_at:'2026-11-03T00:00:00Z'});
  if(method==='GET')return Response.json({...tracking,...change});
  expect(new Headers(init?.headers).get('X-CSRF-Token')).toBe('synthetic-proof');
  expect(new Headers(init?.headers).get('Authorization')).toBeNull();
  const patch=JSON.parse(String(init?.body));
  return Response.json({...tracking,...patch,status:patch.paused===true?'PAUSED':'ACTIVE',...receipt},{status});
 });
 return {calls,transport,client:createBrowserAuthClient({transport,origin:()=> 'https://localhost:5175'})};
}
it('computes only dirty supported fields and preserves unchanged settings',()=>{
 expect(trackingChanges(tracking,false,'900')).toEqual({});
 expect(trackingChanges(tracking,true,'900')).toEqual({paused:true});
 expect(trackingChanges(tracking,false,'1800')).toEqual({interval_seconds:1800});
 expect(trackingPatchInput({paused:false})).toEqual({paused:false});
});
it.each(['','59','0','1.5','1e3','+60','2147483648','900x'])('rejects invalid interval %s',value=>{
 expect(()=>trackingChanges(tracking,false,value)).toThrow();
});
it.each([{}, {owner_id:owner},{paused:'false'},{interval_seconds:null},{paused:false,execute:true}])('rejects empty or unsupported changes %j',value=>{
 expect(()=>trackingPatchInput(value)).toThrow();
});
it('reads fresh settings, confirms owner and saves once with fresh CSRF and matching receipt',async()=>{
 const w=wire();const result=await w.client.watchlistActions.updateTracking(entry,{paused:true,interval_seconds:1800},owner);
 expect(result.paused).toBe(true);expect(result.interval_seconds).toBe(1800);
 expect(w.calls.filter(c=>c.method==='PATCH')).toEqual([{path:`/api/watchlist/${id}/tracking`,method:'PATCH',body:{paused:true,interval_seconds:1800}}]);
 expect(w.calls.filter(c=>c.path==='/api/auth/me').length).toBeGreaterThanOrEqual(2);
});
it('refuses stale saved settings before any mutation',async()=>{
 const w=wire({interval_seconds:1200});
 await expect(w.client.watchlistActions.updateTracking(entry,{paused:true},owner)).rejects.toMatchObject({kind:'conflict'});
 expect(w.calls.some(c=>c.method==='PATCH')).toBe(false);
});
it('refuses native products before requests; no real monitoring admission',async()=>{
 const w=wire();const real={...entry,product:{...entry.product,namespace:'amazon-in' as const,product_id:'B0GQTSHLLR',simulated:false as const,context:{seller_id:null,delivery_region:'PIN:700001',condition:null}}};
 await expect(w.client.watchlistActions.updateTracking(real,{paused:false},owner)).rejects.toMatchObject({kind:'blocked'});
 expect(w.calls).toHaveLength(0);
});
it('rejects a changed authenticated owner before writing',async()=>{
 const w=wire();
 await expect(w.client.watchlistActions.updateTracking(entry,{paused:true},'33333333-3333-4333-8333-333333333333')).rejects.toMatchObject({kind:'csrf'});
 expect(w.calls.some(c=>c.method==='PATCH')).toBe(false);
});
it.each([[401,'session-expired'],[403,'csrf'],[404,'not-found'],[409,'conflict'],[422,'validation'],[429,'rate-limited'],[503,'uncertain']])('never replays tracking failure %s',async(status,kind)=>{
 const w=wire({},status as number);
 await expect(w.client.watchlistActions.updateTracking(entry,{paused:true,interval_seconds:1800},owner)).rejects.toMatchObject({kind});
 expect(w.calls.filter(c=>c.method==='PATCH')).toHaveLength(1);
});
it.each([{subscription_id:owner},{paused:false,status:'ACTIVE'},{interval_seconds:1200},{next_check_at:'2026-11-04T00:00:00Z'}])('requires reload for mismatched receipt %j',async(receipt)=>{
 const w=wire({},200,receipt);
 await expect(w.client.watchlistActions.updateTracking(entry,{paused:true,interval_seconds:1800},owner)).rejects.toMatchObject({kind:'uncertain'});
 expect(w.calls.filter(c=>c.method==='PATCH')).toHaveLength(1);
});
it('checks the owner again after fresh CSRF before allowing a write',async()=>{
 const w=wire();let reads=0;
 const transport:typeof fetch=async(path,init)=>{
  if(String(path)==='/api/auth/me'&&++reads===2)return Response.json({id:'33333333-3333-4333-8333-333333333333',email:'other@example.com',role:'MEMBER',status:'ACTIVE',created_at:'2026-11-03T00:00:00Z'});
  return w.transport(path,init);
 };
 const client=createBrowserAuthClient({transport,origin:()=> 'https://localhost:5175'});
 await expect(client.watchlistActions.updateTracking(entry,{paused:true},owner)).rejects.toMatchObject({kind:'csrf'});
 expect(w.calls.some(c=>c.method==='PATCH')).toBe(false);
});
