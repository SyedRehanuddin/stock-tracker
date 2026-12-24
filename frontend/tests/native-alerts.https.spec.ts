/** Real trusted HTTPS owner settings; multi-receipt/decision display fixtures are synthetic. */
import { randomBytes } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { mkdirSync } from 'node:fs';
import { expect,test,type Page } from '@playwright/test';
const root=fileURLToPath(new URL('../../',import.meta.url));
const prefix='fictional-browser-ui-'+randomBytes(16).toString('hex')+'-',password=randomBytes(24).toString('base64url');let n=0;
const captures=root+'.local-operations/native-alerts/screenshots/';mkdirSync(captures,{recursive:true});
test.setTimeout(60000);
function fixture(action:string){const r=spawnSync(root+'.venv/Scripts/python.exe',['-B',root+'backend/tests/private_alert_browser_harness.py',action,prefix],{cwd:root,encoding:'utf8',windowsHide:true});expect(r.status,'Guarded owned test-only alert graph').toBe(0);}
async function login(page:Page){
 await page.goto('/clair-private/');await expect(page.getByRole('heading',{name:'Sign in privately'})).toBeVisible();const email=prefix+(++n)+'@example.com';
 expect(await page.evaluate(async({email,password})=>{const c=await(await fetch('/api/browser/auth/csrf',{headers:{'X-StockTracker-CSRF':'bootstrap'}})).json();return(await fetch('/api/browser/auth/register',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':c.csrf_token},body:JSON.stringify({email,password})})).status;},{email,password})).toBe(201);
 await page.getByLabel('Email',{exact:true}).fill(email);await page.getByLabel('Password',{exact:true}).fill(password);await page.getByRole('button',{name:'Sign in',exact:true}).click();await expect(page.getByRole('button',{name:'Add product',exact:true})).toBeEnabled();
}
async function add(page:Page,pin='700001'){
 await page.getByRole('button',{name:'Add product',exact:true}).click();await page.getByRole('button',{name:'Amazon India',exact:true}).click();await page.getByLabel('Amazon.in ASIN or product URL').fill('B0GQTSHLLR');await page.getByLabel('Delivery PIN',{exact:true}).fill(pin);await page.getByRole('button',{name:'Add to watchlist',exact:true}).click();await expect(page.getByRole('status').filter({hasText:'Product added to your watchlist.'})).toBeVisible();fixture('claim');
 return await page.evaluate(async pin=>{const list=await(await fetch('/api/watchlist')).json();const sub=list.items.find((e:{product:{context:{delivery_region:string}}})=>e.product.context.delivery_region==='PIN:'+pin).subscription_id as string;const scope=(await(await fetch(`/api/watchlist/${sub}/clair-private/streams`)).json()).items[0] as {stream_id:string;asin:string;pin:string;baseline:string};return {sub,scope};},pin);
}
type Owned=Awaited<ReturnType<typeof add>>;
const pref=(g:Owned)=>`/api/watchlist/${g.sub}/clair-private/streams/${g.scope.stream_id}/alert-preferences`;
const decisions=(g:Owned)=>`/api/watchlist/${g.sub}/clair-private/streams/${g.scope.stream_id}/alert-decision-pages`;
async function open(page:Page,g:Owned){await page.getByLabel('Owned Amazon subscription').selectOption(g.sub);await expect(page.getByRole('heading',{name:'No alert decisions recorded',exact:true})).toBeVisible();await expect(page.getByRole('button',{name:'Save preferences',exact:true})).toBeEnabled();}
const workspace=(page:Page)=>page.getByRole('region',{name:'Private alert workspace',exact:true});
async function save(page:Page,amount='4299.000001'){await page.getByLabel('Enable target-price eligibility').check();await page.getByLabel('Target price (INR)',{exact:true}).fill(amount);await page.getByLabel('Enable restock eligibility').check();await page.getByRole('button',{name:'Save preferences',exact:true}).click();await expect(workspace(page).getByRole('status').filter({hasText:'Preferences saved'})).toContainText('Preferences saved');}
test.beforeAll(()=>fixture('preflight'));test.afterEach(()=>fixture('cleanup'));test.afterAll(()=>fixture('finish'));

test('private native preferences persist exactly, retry idempotently, update watchlist status and remove with confirmation',async({page,context})=>{
 await login(page);const g=await add(page);await open(page,g);const writes:string[]=[];
 page.on('request',r=>{if(r.method()==='PUT'){writes.push(r.postData()??'');expect(r.headers()['authorization']).toBeUndefined();expect(r.headers()['x-csrf-token']).toBeTruthy();}});
 await save(page);await page.getByText('Saved revision',{exact:true}).click();const revision=await page.locator('.alert-revision code').textContent();
 await page.getByRole('button',{name:'Save preferences',exact:true}).click();await expect(workspace(page).getByRole('status').filter({hasText:'Preferences saved'})).toContainText('Preferences saved');expect(await page.locator('.alert-revision code').textContent()).toBe(revision);
 expect(JSON.parse(writes[0]).target_price.amount).toBe('4299.000001');expect(writes).toHaveLength(2);
 await page.getByRole('button',{name:'Back to watchlist',exact:true}).click();await expect(page.getByRole('article')).toContainText('₹4,299.000001');await expect(page.getByRole('article')).toContainText('Monitoring paused');
 await open(page,g);await page.getByRole('button',{name:'Remove alerts for this context',exact:true}).click();await expect(page.getByRole('dialog')).toContainText('Monitoring stays paused');await page.getByRole('button',{name:'Keep alerts',exact:true}).click();expect(writes).toHaveLength(2);
 await page.getByRole('button',{name:'Remove alerts for this context',exact:true}).click();await page.getByRole('button',{name:'Remove alerts',exact:true}).click();await expect(page.getByRole('dialog')).not.toBeVisible();
 await expect(page.getByLabel('Enable target-price eligibility')).not.toBeChecked();await expect(page.getByLabel('Enable restock eligibility')).not.toBeChecked();fixture('claim');
 const cookie=(await context.cookies()).find(c=>c.name==='__Host-stocktracker_session');expect(cookie?.secure&&cookie.httpOnly&&cookie.sameSite==='Lax').toBe(true);
 expect(await page.evaluate(()=>Object.keys(localStorage).filter(key=>key!=='stocktracker.theme'))).toEqual([]);expect(await page.evaluate(()=>Object.keys(sessionStorage))).toEqual([]);expect(await page.evaluate(async()=>await indexedDB.databases())).toEqual([]);
});

test('invalid money never dispatches and different delivery contexts retain separate settings',async({page})=>{
 await login(page);const g=await add(page),other=await add(page,'110001');await open(page,g);let puts=0;page.on('request',r=>{if(r.method()==='PUT')puts++;});
 await page.getByLabel('Enable target-price eligibility').check();await page.getByLabel('Target price (INR)',{exact:true}).fill('4,299');await page.getByRole('button',{name:'Save preferences',exact:true}).click();await expect(workspace(page).getByRole('alert')).toContainText('digits');expect(puts).toBe(0);
 await save(page,'0.000001');fixture('claim');await page.getByLabel('Owned Amazon subscription').selectOption(other.sub);await expect(page.getByLabel('Enable target-price eligibility')).not.toBeChecked();await expect(page.getByLabel('Target price (INR)',{exact:true})).toHaveValue('');
 await page.getByLabel('Owned Amazon subscription').selectOption(g.sub);await expect(page.getByLabel('Target price (INR)',{exact:true})).toHaveValue('0.000001');
});

test('real API rejects missing CSRF and foreign owner access without changing rules',async({page,browser})=>{
 await login(page);const g=await add(page);await open(page,g);
 expect(await page.evaluate(async path=>(await fetch(path,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({target_price:null,restock_enabled:false})})).status,pref(g))).toBe(403);
 const ctx=await browser.newContext({baseURL:'https://localhost:8445'}),other=await ctx.newPage();
 try{await login(other);expect(await other.evaluate(async path=>(await fetch(path)).status,pref(g))).toBe(404);
  expect(await other.evaluate(async path=>{const proof=await(await fetch('/api/browser/auth/csrf',{headers:{'X-StockTracker-CSRF':'bootstrap'}})).json();return(await fetch(path,{method:'PUT',headers:{'Content-Type':'application/json','X-CSRF-Token':proof.csrf_token},body:JSON.stringify({target_price:null,restock_enabled:false})})).status;},pref(g))).toBe(404);
 }finally{await ctx.close();}fixture('claim');
});

for(const [name,width,theme] of [['desktop-dark',1440,'dark'],['mobile-light',390,'light']] as const){
 test(`${name}: native decisions remain unsent and saved price gaps are honest`,async({page})=>{
  await page.setViewportSize({width,height:1000});await page.addInitScript(t=>localStorage.setItem('stocktracker.theme',t),theme);
  const external:string[]=[];page.on('request',r=>{if(new URL(r.url()).hostname!=='localhost')external.push(r.url());});await login(page);const g=await add(page);
  const envelope={...g.scope,subscription_id:g.sub,source_origin:'NATIVE_HTTPS',automatic_monitoring:false,delivery_allowed:false,notice:'Private alert eligibility only; monitoring and external delivery remain disabled.'};
  const values=[4400,4299,null,null,4299,4299],items=values.map((amount,i)=>({observation_id:`33333333-3333-4333-8333-33333333333${i}`,sequence:i+1,availability:i===3?'UNAVAILABLE':amount===null?'UNKNOWN':'AVAILABLE',price:amount===null?null:{amount:String(amount),currency:'INR'},gap_reason:i===3?'MISSING_PRICE':amount===null?'UNKNOWN':null,check_started_at:`2026-10-25T10:0${i}:00Z`,observed_at:i===2?null:`2026-10-25T10:0${i}:01Z`,check_completed_at:`2026-10-25T10:0${i}:02Z`}));
  await page.route(`**/api/watchlist/${g.sub}/clair-private/history-pages?*`,r=>r.fulfill({json:{...g.scope,source_origin:'NATIVE_HTTPS',automatic_monitoring:false,notice:'Private saved provider receipts; not continuous monitoring or independently verified source freshness.',items,extrema:{lowest:{amount:'4299',currency:'INR'},highest:{amount:'4400',currency:'INR'},price_count:4,observation_count:6},snapshot_sequence:6,snapshot_expires_at:new Date(Date.now()+14*60000).toISOString(),next_cursor:null,previous_cursor:null,latest_point:items[5],last_successful_point:items[5],last_successful_price_point:items[5]}}));
  const kinds=['NO_ALERT','TARGET_PRICE','RESTOCK','ALREADY_MET'],sequences=[1,2,5,6];const outcomes=kinds.map((kind,i)=>({id:`44444444-4444-4444-8444-44444444444${i}`,kind,triggering_sequence:sequences[i],previous_sequence:kind==='NO_ALERT'||kind==='ALREADY_MET'?null:sequences[i]-1,target_price:kind==='TARGET_PRICE'||kind==='ALREADY_MET'?{amount:'4300',currency:'INR'}:null,created_at:`2026-10-25T10:0${sequences[i]-1}:03Z`,origin:'NATIVE_HTTPS',delivery_allowed:false}));
  const expires=new Date(Date.now()+14*60000).toISOString();
  await page.route('**'+decisions(g)+'?*',r=>{const older=new URL(r.request().url()).searchParams.get('cursor')?.startsWith('older');return r.fulfill({json:{...envelope,items:older?outcomes.slice(0,2):outcomes.slice(2),snapshot_sequence:6,snapshot_expires_at:expires,next_cursor:older?null:'older_5',previous_cursor:older?'newer_2':null}});});
  await page.getByLabel('Owned Amazon subscription').selectOption(g.sub);await expect(workspace(page).getByText('Restock eligible',{exact:true})).toBeVisible();await expect(workspace(page).getByText('Already met',{exact:true})).toBeVisible();await workspace(page).getByRole('button',{name:'Older',exact:true}).click();await expect(workspace(page).getByText('Target crossed',{exact:true})).toBeVisible();await expect(workspace(page).getByText('Restock eligible',{exact:true})).toHaveCount(0);await expect(workspace(page).getByText(/Not sent/)).toHaveCount(2);await workspace(page).getByRole('button',{name:'Newer',exact:true}).click();await expect(workspace(page).getByText('Restock eligible',{exact:true})).toBeVisible();await expect(workspace(page).getByText('Already met',{exact:true})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);await page.screenshot({path:captures+name+'.png',fullPage:true});expect(external).toEqual([]);
 });
}

test('uncertain saves require manual reconciliation and never automatically repeat',async({page})=>{
 await login(page);const g=await add(page);await open(page,g);let writes=0;
 await page.route('**'+pref(g),r=>{if(r.request().method()==='PUT'){writes++;return r.fulfill({status:503,json:{detail:'private-marker'}});}return r.continue();});
 await page.getByLabel('Enable restock eligibility').check();await page.getByRole('button',{name:'Save preferences',exact:true}).click();await expect(workspace(page).getByRole('alert')).toContainText('Reload');await expect(page.getByRole('button',{name:'Save preferences',exact:true})).toBeDisabled();expect(writes).toBe(1);
 await page.unroute('**'+pref(g));await page.getByRole('button',{name:'Reload saved settings',exact:true}).click();await expect(page.getByLabel('Enable restock eligibility')).not.toBeChecked();
});

test('expired mutation removes native settings and history instead of retaining private data',async({page})=>{
 await login(page);const g=await add(page);await open(page,g);await page.route('**'+pref(g),r=>r.request().method()==='PUT'?r.fulfill({status:401,json:{detail:'expired'}}):r.continue());
 await page.getByLabel('Enable restock eligibility').check();await page.getByRole('button',{name:'Save preferences',exact:true}).click();await expect(page.getByRole('heading',{name:'Sign in privately'})).toBeVisible();await expect(workspace(page)).toHaveCount(0);
});

test('ordinary Vite HTTP paths cannot serve native alert reads or writes',async({request})=>{
 const path='/api/watchlist/11111111-1111-4111-8111-111111111111/clair-private/streams/22222222-2222-4222-8222-222222222222/alert-preferences';
 expect((await request.get('http://127.0.0.1:5176'+path)).status()).toBe(403);expect((await request.put('http://127.0.0.1:5176'+path,{data:{target_price:null,restock_enabled:false}})).status()).toBe(403);
});
