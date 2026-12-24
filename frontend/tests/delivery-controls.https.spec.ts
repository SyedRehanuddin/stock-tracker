/** Real trusted owner sessions; delivery payloads are isolated UI fixtures, never live sends. */
import { randomBytes } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { mkdirSync } from 'node:fs';
import { expect,test,type Page } from '@playwright/test';
const root=fileURLToPath(new URL('../../',import.meta.url));
const prefix='fictional-browser-ui-'+randomBytes(16).toString('hex')+'-',password=randomBytes(24).toString('base64url');let count=0;
const captures=root+'.local-operations/delivery-controls/screenshots/';
const id='22222222-2222-4222-8222-222222222222';
test.setTimeout(60000);
function fixture(action:string){const r=spawnSync(root+'.venv/Scripts/python.exe',['-B',root+'backend/tests/private_alert_browser_harness.py',action,prefix],{cwd:root,encoding:'utf8',windowsHide:true});expect(r.status,'Guarded owned test-only graph').toBe(0);}
async function login(page:Page){
 await page.goto('/clair-private/');await expect(page.getByRole('heading',{name:'Sign in privately'})).toBeVisible();const email=prefix+(++count)+'@example.com';
 expect(await page.evaluate(async({email,password})=>{const c=await(await fetch('/api/browser/auth/csrf',{headers:{'X-StockTracker-CSRF':'bootstrap'}})).json();return(await fetch('/api/browser/auth/register',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':c.csrf_token},body:JSON.stringify({email,password})})).status;},{email,password})).toBe(201);
 await page.getByLabel('Email',{exact:true}).fill(email);await page.getByLabel('Password',{exact:true}).fill(password);await page.getByRole('button',{name:'Sign in',exact:true}).click();await expect(page.getByRole('button',{name:'Add product',exact:true})).toBeEnabled();fixture('claim');
}
async function open(page:Page){await page.getByRole('button',{name:'Monitoring & notifications',exact:true}).click();await expect(panel(page)).toBeVisible();}
const panel=(page:Page)=>page.getByRole('region',{name:'Tracking delivery controls',exact:true});
function data(){
 const off={preference_enabled:false,recipient_verified:false,recipient_consented:false,authorization_present:false,provenance:'NONE',reason:'CHANNEL_DISABLED'};
 return {offline_only:true,external_delivery_enabled:false,real_delivery_authorized:false,preferences:{email_enabled:false,telegram_enabled:false,revision:null as string|null},channels:{EMAIL:{...off},TELEGRAM:{...off}},items:[{id,kind:'RESTOCK',channel:'EMAIL',state:'PENDING',attempt_count:0,created_at:'2026-10-28T10:00:00Z',available_at:'2026-10-28T10:01:00Z',terminal_reason:null as string|null,origin:'OFFLINE_FIXTURE',product:{asin:'B0GQTSHLLR',pin:'700001' as string|null,provider:'clair'},check_completed_at:'2026-10-28T09:59:00Z' as string|null,price:{amount:'1234.567890',currency:'INR'} as {amount:string;currency:string}|null,can_cancel:true}],history_limit:20,has_more:false};
}
test.beforeAll(()=>fixture('preflight'));test.afterEach(()=>fixture('cleanup'));test.afterAll(()=>fixture('finish'));

test('empty owner API shows separate tracking consent, verification gates and no substituted jobs',async({page,request})=>{
 await login(page);await open(page);await expect(panel(page).getByRole('heading',{name:'No offline delivery records'})).toBeVisible();await expect(panel(page)).toContainText('Real delivery locked');await expect(panel(page)).toContainText('Recipient verification required');
 await expect(panel(page).locator('.tracking-delivery-channel').first()).toHaveCSS('display','grid');
 await expect(panel(page).getByLabel('Email tracking consent',{exact:true})).not.toBeChecked();await expect(panel(page).getByLabel('Telegram tracking consent',{exact:true})).not.toBeChecked();await expect(page.getByRole('heading',{name:'Notifications Not Sent',exact:true})).toBeVisible();
 expect((await request.get('http://127.0.0.1:5176/api/notification-private')).status()).toBe(403);
});

test('actual HTTPS consent save round-trips without recipient proof or delivery work',async({page})=>{
 await login(page);await open(page);
 await panel(page).getByLabel('Email tracking consent',{exact:true}).check();
 await panel(page).getByLabel('Telegram tracking consent',{exact:true}).check();
 await panel(page).getByRole('button',{name:'Save tracking consent'}).click();
 await expect(panel(page).getByRole('status')).toContainText('Tracking consent saved');
 await panel(page).getByRole('button',{name:'Reload delivery controls'}).click();
 await expect(panel(page).getByLabel('Email tracking consent',{exact:true})).toBeChecked();
 await expect(panel(page).getByLabel('Telegram tracking consent',{exact:true})).toBeChecked();
 await expect(panel(page).getByRole('heading',{name:'No offline delivery records'})).toBeVisible();
 await expect(panel(page)).toContainText('Recipient verification required');
 const saved=await page.evaluate(async()=>{const response=await fetch('/api/notification-private');return {status:response.status,body:await response.json()};});
 expect(saved.status).toBe(200);expect(saved.body.items).toEqual([]);expect(saved.body.external_delivery_enabled).toBe(false);expect(saved.body.real_delivery_authorized).toBe(false);
 fixture('claim');
});
test('tracking consent is explicit and separate; cancellation needs confirmation and fresh CSRF',async({page})=>{
 await login(page);const value=data(),writes:string[]=[];
 await page.route('**/api/notification-private',r=>r.fulfill({json:value}));
 await page.route('**/api/notification-private/preferences',r=>{expect(r.request().method()).toBe('PUT');expect(r.request().headers()['x-csrf-token']).toBeTruthy();expect(r.request().headers()['authorization']).toBeUndefined();expect(r.request().postDataJSON()).toEqual({email_enabled:true,telegram_enabled:false});writes.push('preferences');value.preferences={email_enabled:true,telegram_enabled:false,revision:id};value.channels.EMAIL={...value.channels.EMAIL,preference_enabled:true,reason:'RECIPIENT_VERIFICATION_REQUIRED'};return r.fulfill({json:{offline_only:true,external_delivery_enabled:false,preferences:value.preferences}});});
 await page.route('**/api/notification-private/'+id+'/cancel',r=>{expect(r.request().method()).toBe('POST');expect(r.request().headers()['x-csrf-token']).toBeTruthy();expect(r.request().postDataJSON()).toEqual({cancel:true});writes.push('cancel');value.items[0]={...value.items[0],state:'CANCELED',terminal_reason:'AUTHORIZATION_REVOKED',can_cancel:false};return r.fulfill({json:{offline_only:true,external_delivery_enabled:false,id,state:'CANCELED'}});});
 await open(page);await panel(page).getByLabel('Email tracking consent',{exact:true}).check();await panel(page).getByRole('button',{name:'Save tracking consent'}).click();await expect(panel(page).getByRole('status')).toContainText('Tracking consent saved');await expect(panel(page).getByRole('button',{name:'Save tracking consent'})).toBeDisabled();
 await panel(page).getByRole('button',{name:'Reload delivery controls'}).click();await panel(page).getByRole('button',{name:'Cancel offline work'}).click();await page.getByRole('button',{name:'Keep offline work'}).click();expect(writes).toEqual(['preferences']);
 await panel(page).getByRole('button',{name:'Cancel offline work'}).click();await page.getByRole('button',{name:'Confirm cancellation'}).click();await expect(panel(page).getByRole('status')).toContainText('Canceled');await panel(page).getByRole('button',{name:'Reload delivery controls'}).click();await expect(panel(page).getByRole('button',{name:'Cancel offline work'})).toHaveCount(0);expect(writes).toEqual(['preferences','cancel']);fixture('claim');
});
test('unconfirmed cancellation requires deliberate reload and cannot repeat',async({page})=>{
 await login(page);let writes=0;await page.route('**/api/notification-private',r=>r.fulfill({json:data()}));await page.route('**/api/notification-private/'+id+'/cancel',r=>{writes++;return r.fulfill({status:503,json:{detail:'sensitive-marker'}});});await open(page);
 await panel(page).getByRole('button',{name:'Cancel offline work'}).click();await page.getByRole('button',{name:'Confirm cancellation'}).click();await expect(page.getByRole('dialog').getByRole('alert')).toContainText('Reload');await expect(page.getByRole('button',{name:'Confirm cancellation'})).toBeDisabled();await expect(panel(page)).not.toContainText('sensitive-marker');expect(writes).toBe(1);
});
test('unsafe evidence is rejected and session expiry removes private controls',async({page})=>{
 await login(page);await page.route('**/api/notification-private',r=>r.fulfill({json:{...data(),real_delivery_authorized:true}}));await open(page);await expect(panel(page).getByRole('alert')).toContainText('could not be validated');await expect(panel(page).getByLabel('Email tracking consent',{exact:true})).toHaveCount(0);
 await page.unroute('**/api/notification-private');await page.route('**/api/notification-private',r=>r.fulfill({status:401,json:{detail:'expired'}}));await panel(page).getByRole('button',{name:'Reload delivery controls'}).click();await expect(page.getByRole('heading',{name:'Sign in privately'})).toBeVisible();await expect(panel(page)).toHaveCount(0);
});
test('session recheck closes cancellation without restoring it afterward',async({page})=>{
 await login(page);await page.route('**/api/notification-private',r=>r.fulfill({json:data()}));await open(page);await panel(page).getByRole('button',{name:'Cancel offline work'}).click();await expect(page.getByRole('dialog')).toBeVisible();
 let release!:()=>void;const held=new Promise<void>(resolve=>{release=resolve;});await page.route('**/api/auth/me',async r=>{await held;await r.continue();});
 await page.evaluate(()=>window.dispatchEvent(new Event('focus')));await expect(page.getByRole('dialog')).not.toBeVisible();release();await expect(panel(page).getByRole('button',{name:'Cancel offline work'})).toBeEnabled();await expect(page.getByRole('dialog')).not.toBeVisible();
});
for(const [name,width,theme] of [['desktop-dark',1440,'dark'],['desktop-light',1440,'light'],['mobile-dark',390,'dark'],['mobile-light',390,'light']] as const){
 test(`${name}: honest fake acceptance, PIN/GENERAL and missing price without external requests`,async({page})=>{
  await page.setViewportSize({width,height:1000});await page.addInitScript(t=>localStorage.setItem('stocktracker.theme',t),theme);const external:string[]=[];page.on('request',r=>{if(new URL(r.url()).hostname!=='localhost')external.push(new URL(r.url()).hostname);});await login(page);const value=data();
  value.items[0]={...value.items[0],state:'TEST_ACCEPTED',terminal_reason:'LOCAL_TEST_ACCEPTED',attempt_count:1,can_cancel:false};value.items.push({...value.items[0],id:'33333333-3333-4333-8333-333333333333',product:{asin:'B0GQTSHLLR',pin:null,provider:'amazon-scraper-api'},price:null,check_completed_at:null});
  await page.route('**/api/notification-private',r=>r.fulfill({json:value}));await open(page);await expect(panel(page)).toContainText('Accepted by fake transport · Not sent');await expect(panel(page)).toContainText('PIN 700001');await expect(panel(page)).toContainText('GENERAL · Location unverified');await expect(panel(page)).toContainText('Price not recorded');expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);mkdirSync(captures,{recursive:true});await page.screenshot({path:captures+name+'.png',fullPage:true});expect(external).toEqual([]);
 });
}
