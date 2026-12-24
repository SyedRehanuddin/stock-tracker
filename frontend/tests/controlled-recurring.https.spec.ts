/** Real trusted HTTPS owner sessions; approved-plan payloads below are synthetic UI fixtures. */
import { randomBytes } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { mkdirSync } from 'node:fs';
import { expect,test,type Page } from '@playwright/test';
const root=fileURLToPath(new URL('../../',import.meta.url));
const prefix='fictional-browser-ui-'+randomBytes(16).toString('hex')+'-',password=randomBytes(24).toString('base64url');let count=0;
const captures=root+'.local-operations/controlled-recurring/screenshots/';mkdirSync(captures,{recursive:true});
test.setTimeout(60000);
function fixture(action:string){const r=spawnSync(root+'.venv/Scripts/python.exe',['-B',root+'backend/tests/private_alert_browser_harness.py',action,prefix],{cwd:root,encoding:'utf8',windowsHide:true});expect(r.status,'Guarded owned test-only graph').toBe(0);}
async function login(page:Page){
 await page.goto('/clair-private/');await expect(page.getByRole('heading',{name:'Sign in privately'})).toBeVisible();const email=prefix+(++count)+'@example.com';
 expect(await page.evaluate(async({email,password})=>{const c=await(await fetch('/api/browser/auth/csrf',{headers:{'X-StockTracker-CSRF':'bootstrap'}})).json();return(await fetch('/api/browser/auth/register',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':c.csrf_token},body:JSON.stringify({email,password})})).status;},{email,password})).toBe(201);
 await page.getByLabel('Email',{exact:true}).fill(email);await page.getByLabel('Password',{exact:true}).fill(password);await page.getByRole('button',{name:'Sign in',exact:true}).click();await expect(page.getByRole('button',{name:'Add product',exact:true})).toBeEnabled();
}
async function add(page:Page,pin='700001'){
 await page.getByRole('button',{name:'Add product',exact:true}).click();await page.getByRole('button',{name:'Amazon India',exact:true}).click();await page.getByLabel('Amazon.in ASIN or product URL').fill('B0GQTSHLLR');await page.getByLabel('Delivery PIN',{exact:true}).fill(pin);await page.getByRole('button',{name:'Add to watchlist',exact:true}).click();await expect(page.getByRole('status').filter({hasText:'Product added to your watchlist.'})).toBeVisible();fixture('claim');
 return page.evaluate(async pin=>{const list=await(await fetch('/api/watchlist')).json();return list.items.find((e:{product:{context:{delivery_region:string}}})=>e.product.context.delivery_region==='PIN:'+pin).subscription_id as string;},pin);
}
async function open(page:Page){await page.getByRole('button',{name:'Monitoring & notifications',exact:true}).click();await expect(page.getByRole('heading',{name:'Controlled offline monitoring'})).toBeVisible();}
const panel=(page:Page)=>page.getByRole('region',{name:'Controlled offline recurring plans',exact:true});
function data(sub:string){return {subscription_id:sub,asin:'B0GQTSHLLR',pin:'700001',provider:'clair',offline_only:true,lifecycle_available:true,live_execution_enabled:false,external_delivery_enabled:false,reason:'OFFLINE_TEST_ONLY',items:[{id:'22222222-2222-4222-8222-222222222222',state:'CONSENT_REQUIRED',expires_at:new Date(Date.now()+300000).toISOString(),consented_at:null as string|null,revoked_at:null as string|null,max_checks:2,admitted_checks:0,interval_seconds:90,max_debit_micro_usd:23000,next_candidate_at:null}]};}
test.beforeAll(()=>fixture('preflight'));test.afterEach(()=>fixture('cleanup'));test.afterAll(()=>fixture('finish'));

test('real empty plan API cannot provision funding or accept forged consent',async({page,request})=>{
 await login(page);const sub=await add(page);await open(page);await expect(panel(page).getByRole('heading',{name:'No reviewed offline plan'})).toBeVisible();
 const path='/api/monitoring-private/subscriptions/'+sub+'/recurring/22222222-2222-4222-8222-222222222222';
 expect(await page.evaluate(async path=>(await fetch(path,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:true})})).status,path)).toBe(403);
 expect(await page.evaluate(async path=>{const c=await(await fetch('/api/browser/auth/csrf',{headers:{'X-StockTracker-CSRF':'bootstrap'}})).json();return(await fetch(path,{method:'PUT',headers:{'Content-Type':'application/json','X-CSRF-Token':c.csrf_token},body:JSON.stringify({enabled:true})})).status;},path)).toBe(404);
 expect((await request.put('http://127.0.0.1:5176'+path,{data:{enabled:true}})).status()).toBe(403);fixture('claim');
});

test('finite offline consent and revocation need explicit confirmation and fresh session CSRF',async({page})=>{
 await login(page);const sub=await add(page),value=data(sub),writes:boolean[]=[];const path='/api/monitoring-private/subscriptions/'+sub+'/recurring';
 await page.route('**'+path,r=>r.fulfill({json:value}));
 await page.route('**'+path+'/*',r=>{expect(r.request().method()).toBe('PUT');expect(r.request().headers()['x-csrf-token']).toBeTruthy();expect(r.request().headers()['authorization']).toBeUndefined();const enabled=r.request().postDataJSON().enabled as boolean;writes.push(enabled);value.items[0].state=enabled?'READY':'REVOKED';if(enabled)value.items[0].consented_at=new Date().toISOString();else value.items[0].revoked_at=new Date().toISOString();return r.fulfill({json:{grant_id:value.items[0].id,state:value.items[0].state,live_execution_enabled:false}});});
 await open(page);await panel(page).getByRole('button',{name:'Review offline consent'}).click();await expect(page.getByRole('button',{name:'Confirm offline consent'})).toBeDisabled();await page.getByRole('button',{name:'Keep current state'}).click();expect(writes).toEqual([]);
 await panel(page).getByRole('button',{name:'Review offline consent'}).click();await page.getByLabel('I explicitly consent to this finite OFFLINE plan').check();await page.getByRole('button',{name:'Confirm offline consent'}).click();await expect(panel(page).getByRole('status')).toContainText('No execution was performed');
 await panel(page).getByRole('button',{name:'Reload saved plan'}).click();await expect(panel(page)).toContainText('Ready for an explicit offline step');
 await panel(page).getByRole('button',{name:'Revoke offline plan'}).click();await page.getByRole('button',{name:'Confirm revocation'}).click();await expect(panel(page).getByRole('status')).toContainText('Historical evidence is retained');
 await panel(page).getByRole('button',{name:'Reload saved plan'}).click();await expect(panel(page)).toContainText('Owner consent revoked');await expect(panel(page).getByRole('button',{name:'Review offline consent'})).toHaveCount(0);expect(writes).toEqual([true,false]);fixture('claim');
});

test('expired, failed and budget blocked plans cannot silently renew or execute',async({page})=>{
 await login(page);const sub=await add(page),value=data(sub);await page.route('**/api/monitoring-private/subscriptions/'+sub+'/recurring',r=>r.fulfill({json:value}));await open(page);
 for(const [state,label] of [['BUDGET_BLOCKED','Free budget blocked'],['FAILED','reviewed recovery required'],['EXHAUSTED','Finite request limit reached'],['EXPIRED','Consent expired']]){
  value.items[0].state=state;value.items[0].admitted_checks=state==='EXHAUSTED'?value.items[0].max_checks:0;value.items[0].consented_at=new Date().toISOString();await panel(page).getByRole('button',{name:'Reload offline plans'}).click();await expect(panel(page)).toContainText(label);await expect(panel(page).getByRole('button',{name:'Review offline consent'})).toHaveCount(0);
 }
});

test('unconfirmed saves require reload and never repeat automatically',async({page})=>{
 await login(page);const sub=await add(page),value=data(sub);let writes=0;const path='/api/monitoring-private/subscriptions/'+sub+'/recurring';
 await page.route('**'+path,r=>r.fulfill({json:value}));await page.route('**'+path+'/*',r=>{writes++;return r.fulfill({status:503,json:{detail:'sensitive-marker'}});});await open(page);
 await panel(page).getByRole('button',{name:'Review offline consent'}).click();await page.getByLabel('I explicitly consent to this finite OFFLINE plan').check();await page.getByRole('button',{name:'Confirm offline consent'}).click();await expect(page.getByRole('dialog').getByRole('alert')).toContainText('Reload');await expect(page.getByRole('button',{name:'Confirm offline consent'})).toBeDisabled();expect(writes).toBe(1);await expect(panel(page)).not.toContainText('sensitive-marker');
});

test('session expiry removes controls and different PINs cannot inherit consent',async({page})=>{
 await login(page);const sub=await add(page),other=await add(page,'110001'),value=data(sub);await page.route('**/api/monitoring-private/subscriptions/'+sub+'/recurring',r=>r.fulfill({json:value}));await open(page);await page.getByLabel('Product for monitoring settings').selectOption(sub);await expect(panel(page).getByRole('button',{name:'Review offline consent'})).toBeVisible();
 await page.getByLabel('Product for monitoring settings').selectOption(other);await expect(panel(page).getByRole('heading',{name:'No reviewed offline plan'})).toBeVisible();await expect(panel(page).getByRole('button',{name:'Review offline consent'})).toHaveCount(0);
 await page.route('**/api/monitoring-private/subscriptions/'+other+'/recurring',r=>r.fulfill({status:401,json:{detail:'expired'}}));await panel(page).getByRole('button',{name:'Reload offline plans'}).click();await expect(page.getByRole('heading',{name:'Sign in privately'})).toBeVisible();
});

for(const [name,width,theme] of [['desktop-dark',1440,'dark'],['mobile-light',390,'light']] as const){
 test(`${name}: readable finite consent and no external requests`,async({page})=>{
  await page.setViewportSize({width,height:1000});await page.addInitScript(t=>localStorage.setItem('stocktracker.theme',t),theme);const external:string[]=[];page.on('request',r=>{if(new URL(r.url()).hostname!=='localhost')external.push(new URL(r.url()).hostname);});
  await login(page);const sub=await add(page),value=data(sub);await page.route('**/api/monitoring-private/subscriptions/'+sub+'/recurring',r=>r.fulfill({json:value}));await open(page);await expect(panel(page)).toContainText('$0.023');await expect(panel(page)).toContainText('0 / 2 admitted');expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);await page.screenshot({path:captures+name+'.png',fullPage:true});
  await panel(page).getByRole('button',{name:'Review offline consent'}).click();expect((await page.getByLabel('I explicitly consent to this finite OFFLINE plan').boundingBox())?.width).toBeGreaterThan(0);expect(external).toEqual([]);
 });
}


const nativePanel=(page:Page)=>page.getByRole('region',{name:'Finite native Clair plans',exact:true});
function nativeData(sub:string){return {...data(sub),offline_only:false,source_origin:'NATIVE_HTTPS',automatic_monitoring:false,reason:'NATIVE_PILOT_ONLY'};}

test('real native plan boundary needs owner session and fresh CSRF; public proxy refuses',async({page,request})=>{
 await login(page);const sub=await add(page);await open(page);
 await expect(nativePanel(page).getByRole('heading',{name:'No reviewed native pilot'})).toBeVisible();
 const path='/api/monitoring-private/subscriptions/'+sub+'/native-recurring/22222222-2222-4222-8222-222222222222';
 expect(await page.evaluate(async path=>(await fetch(path,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:true})})).status,path)).toBe(403);
 expect(await page.evaluate(async path=>{const c=await(await fetch('/api/browser/auth/csrf',{headers:{'X-StockTracker-CSRF':'bootstrap'}})).json();return(await fetch(path,{method:'PUT',headers:{'Content-Type':'application/json','X-CSRF-Token':c.csrf_token},body:JSON.stringify({enabled:true})})).status;},path)).toBe(404);
 expect((await request.get('http://127.0.0.1:5176'+path.slice(0,path.lastIndexOf('/')))).status()).toBe(403);fixture('claim');
});

for(const [name,width,theme] of [['native-desktop-dark',1440,'dark'],['native-tablet-light',768,'light'],['native-mobile-light',390,'light']] as const){
 test(`${name}: distinct finite pilot consent, revocation and no live dispatch`,async({page})=>{
  await page.setViewportSize({width,height:1000});await page.addInitScript(t=>localStorage.setItem('stocktracker.theme',t),theme);
  const external:string[]=[];page.on('request',r=>{if(new URL(r.url()).hostname!=='localhost')external.push(new URL(r.url()).hostname);});
  await login(page);const sub=await add(page),value=nativeData(sub),writes:boolean[]=[];
  const path='/api/monitoring-private/subscriptions/'+sub+'/native-recurring';
  await page.route('**'+path,r=>r.fulfill({json:value}));
  await page.route('**'+path+'/*',r=>{expect(r.request().method()).toBe('PUT');expect(r.request().headers()['x-csrf-token']).toBeTruthy();expect(r.request().headers()['authorization']).toBeUndefined();const enabled=r.request().postDataJSON().enabled as boolean;writes.push(enabled);value.items[0].state=enabled?'READY':'REVOKED';if(enabled)value.items[0].consented_at=new Date().toISOString();else value.items[0].revoked_at=new Date().toISOString();return r.fulfill({json:{grant_id:value.items[0].id,state:value.items[0].state,live_execution_enabled:false}});});
  await open(page);await expect(nativePanel(page)).toContainText('Maximum approved Free usage');
  await nativePanel(page).getByRole('button',{name:'Review native consent'}).click();
  await expect(page.getByRole('button',{name:'Confirm native consent'})).toBeDisabled();
  await page.getByLabel('I explicitly consent to this finite Clair pilot').check();
  await page.getByRole('button',{name:'Confirm native consent'}).click();
  await expect(nativePanel(page).getByRole('status')).toContainText('No execution was performed');
  await nativePanel(page).getByRole('button',{name:'Reload saved plan'}).click();await expect(nativePanel(page)).toContainText('Ready for a separately authorized pilot step');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:captures+name+'.png',fullPage:true});
  await nativePanel(page).getByRole('button',{name:'Revoke native plan'}).click();await page.getByRole('button',{name:'Confirm revocation'}).click();
  await expect(nativePanel(page).getByRole('status')).toContainText('Historical evidence is retained');
  await nativePanel(page).getByRole('button',{name:'Reload saved plan'}).click();await expect(nativePanel(page)).toContainText('Owner consent revoked');
  expect(writes).toEqual([true,false]);expect(external).toEqual([]);fixture('claim');
 });
}
