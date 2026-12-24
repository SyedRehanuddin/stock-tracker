/** Trusted TLS and guarded owned test data only. No provider/delivery execution. */
import { randomBytes } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { mkdirSync } from 'node:fs';
import { expect,test,type Page } from '@playwright/test';
const root=fileURLToPath(new URL('../../',import.meta.url));
const prefix='fictional-browser-ui-'+randomBytes(16).toString('hex')+'-',password=randomBytes(24).toString('base64url');let n=0;
const captures=root+'.local-operations/monitoring-readiness/screenshots/';mkdirSync(captures,{recursive:true});
test.setTimeout(60000);
function fixture(action:string){const r=spawnSync(root+'.venv/Scripts/python.exe',['-B',root+'backend/tests/private_alert_browser_harness.py',action,prefix],{cwd:root,encoding:'utf8',windowsHide:true});expect(r.status,'Guarded owned test-only graph').toBe(0);}
async function login(page:Page){
 await page.goto('/clair-private/');await expect(page.getByRole('heading',{name:'Sign in privately'})).toBeVisible();const email=prefix+(++n)+'@example.com';
 expect(await page.evaluate(async({email,password})=>{const c=await(await fetch('/api/browser/auth/csrf',{headers:{'X-StockTracker-CSRF':'bootstrap'}})).json();return(await fetch('/api/browser/auth/register',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':c.csrf_token},body:JSON.stringify({email,password})})).status;},{email,password})).toBe(201);
 await page.getByLabel('Email',{exact:true}).fill(email);await page.getByLabel('Password',{exact:true}).fill(password);await page.getByRole('button',{name:'Sign in',exact:true}).click();await expect(page.getByRole('button',{name:'Add product',exact:true})).toBeEnabled();
}
async function add(page:Page,pin='700001'){
 await page.getByRole('button',{name:'Add product',exact:true}).click();await page.getByRole('button',{name:'Amazon India',exact:true}).click();await page.getByLabel('Amazon.in ASIN or product URL').fill('B0GQTSHLLR');await page.getByLabel('Delivery PIN',{exact:true}).fill(pin);await page.getByRole('button',{name:'Add to watchlist',exact:true}).click();await expect(page.getByRole('status').filter({hasText:'Product added to your watchlist.'})).toBeVisible();fixture('claim');
 return page.evaluate(async pin=>{const list=await(await fetch('/api/watchlist')).json();return list.items.find((e:{product:{context:{delivery_region:string}}})=>e.product.context.delivery_region==='PIN:'+pin).subscription_id as string;},pin);
}
async function open(page:Page){await page.getByRole('button',{name:'Monitoring & notifications',exact:true}).click();await expect(page.getByRole('heading',{name:'Monitoring, on your terms.'})).toBeVisible();await expect(page.getByRole('button',{name:'Save account preferences',exact:true})).toBeEnabled();}
test.beforeAll(()=>fixture('preflight'));test.afterEach(()=>fixture('cleanup'));test.afterAll(()=>fixture('finish'));

test('real preference and frequency saves use fresh CSRF and preserve PAUSED scheduling',async({page,context})=>{
 await login(page);const sub=await add(page);const before=await page.evaluate(async sub=>(await(await fetch('/api/watchlist/'+sub+'/tracking')).json()),sub);
 await open(page);const writes:string[]=[];page.on('request',r=>{if(['PUT','PATCH'].includes(r.method())){writes.push(r.url());expect(r.headers()['x-csrf-token']).toBeTruthy();expect(r.headers()['authorization']).toBeUndefined();}});
 await page.getByLabel('Allow future monitoring requests').uncheck();await page.getByLabel('Email preference',{exact:true}).uncheck();await page.getByRole('button',{name:'Save account preferences',exact:true}).click();await expect(page.getByRole('status').filter({hasText:'Preferences saved.'})).toBeVisible();
 await page.getByRole('button',{name:'Reload account preferences'}).click();await expect(page.getByLabel('Allow future monitoring requests')).not.toBeChecked();
 await page.getByLabel('Desired check interval (seconds)',{exact:true}).fill('1800');await page.getByRole('button',{name:'Save desired frequency'}).click();await expect(page.getByRole('status').filter({hasText:'Desired frequency saved.'})).toBeVisible();fixture('claim');
 const after=await page.evaluate(async sub=>(await(await fetch('/api/watchlist/'+sub+'/tracking')).json()),sub);expect(after.status).toBe('PAUSED');expect(after.next_check_at).toBe(before.next_check_at);expect(after.interval_seconds).toBe(1800);expect(writes).toHaveLength(2);
 const cookie=(await context.cookies()).find(c=>c.name==='__Host-stocktracker_session');expect(cookie?.secure&&cookie.httpOnly&&cookie.sameSite==='Lax').toBe(true);
 expect(await page.evaluate(()=>Object.keys(localStorage).filter(k=>k!=='stocktracker.theme'))).toEqual([]);expect(await page.evaluate(()=>Object.keys(sessionStorage))).toEqual([]);
});

test('fictional dry runs explain sharing and all refusals without creating records',async({page})=>{
 await login(page);await add(page);await open(page);
 for(const scenario of ['READY','PAUSED','BUDGET_EMPTY','UNCERTAIN_BILLING','EXPIRED_APPROVAL','CONCURRENT_CLAIM','EMERGENCY_STOP']){
  await page.getByLabel('Fictional scenario',{exact:true}).selectOption(scenario);await page.getByRole('button',{name:'Run fictional dry run'}).click();await expect(page.locator('.monitor-plan li')).toHaveCount(3);await expect(page.locator('.monitor-dry-run')).toContainText(scenario==='READY'?'2 hypothetical checks':'0 hypothetical checks');
 }
 await page.getByText('Fictional email & Telegram previews',{exact:true}).click();await expect(page.locator('.monitor-dry-run pre')).toHaveCount(2);await expect(page.locator('.monitor-dry-run')).toContainText('SIMULATED');fixture('claim');
});

test('owned PIN settings cannot cross accounts, omit CSRF or pass through Vite',async({page,browser,request})=>{
 await login(page);const sub=await add(page);await add(page,'110001');await open(page);await page.getByLabel('Product for monitoring settings').selectOption(sub);
 const path='/api/monitoring-private/subscriptions/'+sub;
 expect(await page.evaluate(async path=>(await fetch(path+'/interval',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({interval_seconds:900})})).status,path)).toBe(403);
 const ctx=await browser.newContext({baseURL:'https://localhost:8445'}),other=await ctx.newPage();try{await login(other);expect(await other.evaluate(async path=>(await fetch(path)).status,path)).toBe(404);}finally{await ctx.close();}
 expect((await request.get('http://127.0.0.1:5176'+path)).status()).toBe(403);expect((await request.put('http://127.0.0.1:5176'+path+'/interval',{data:{interval_seconds:900}})).status()).toBe(403);
 expect((await request.get('http://127.0.0.1:5176/api/monitoring-private/simulation')).status()).toBe(403);fixture('claim');
});

test('uncertain saves do not retry and require reloading current owner settings',async({page})=>{
 await login(page);await add(page);await open(page);let writes=0;
 await page.route('**/api/settings',r=>{if(r.request().method()==='PATCH'){writes++;return r.fulfill({status:503,json:{detail:'sensitive-provider-marker'}});}return r.continue();});
 await page.getByLabel('Allow future monitoring requests').uncheck();await page.getByRole('button',{name:'Save account preferences'}).click();await expect(page.getByRole('alert')).toContainText('Reload');await expect(page.getByRole('button',{name:'Save account preferences'})).toBeDisabled();expect(writes).toBe(1);await expect(page.locator('.monitor-workspace')).not.toContainText('sensitive-provider-marker');
 await page.unroute('**/api/settings');await page.getByRole('button',{name:'Reload account preferences'}).click();await expect(page.getByLabel('Allow future monitoring requests')).toBeChecked();
});

test('expired readiness read removes the private workspace',async({page})=>{
 await login(page);const sub=await add(page);await page.route('**/api/monitoring-private/subscriptions/'+sub,r=>r.fulfill({status:401,json:{detail:'expired'}}));await page.getByRole('button',{name:'Monitoring & notifications'}).click();await expect(page.getByRole('heading',{name:'Sign in privately'})).toBeVisible();await expect(page.locator('.monitor-workspace')).toHaveCount(0);
});

for(const [name,width,theme] of [['desktop-dark',1440,'dark'],['mobile-light',390,'light']] as const){
 test(`${name}: honest readiness, empty notifications and accessible fictional previews`,async({page})=>{
  await page.setViewportSize({width,height:1000});await page.addInitScript(t=>localStorage.setItem('stocktracker.theme',t),theme);const external:string[]=[];page.on('request',r=>{if(new URL(r.url()).hostname!=='localhost')external.push(new URL(r.url()).hostname);});
  await login(page);await add(page);await open(page);await expect(page.getByRole('heading',{name:'No internal notification records'})).toBeVisible();await expect(page.locator('.monitor-readiness')).toContainText('Monitoring Paused');await expect(page.locator('.monitor-readiness')).toContainText('Not scheduled');await expect(page.locator('.monitor-readiness')).toContainText('No verified saved check');
  const box=await page.getByLabel('Allow future monitoring requests').boundingBox();expect(box?.width).toBe(20);expect(box?.height).toBe(20);
  expect(await page.locator('.monitor-check').evaluateAll(labels=>labels.every(label=>{const p=label.getBoundingClientRect(),s=label.querySelector('span')!.getBoundingClientRect();return s.right<=p.right+1&&s.left>=p.left;}))).toBe(true);
  await page.getByRole('button',{name:'Run fictional dry run'}).click();await expect(page.locator('.monitor-plan li')).toHaveCount(3);expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);await page.screenshot({path:captures+name+'.png',fullPage:true});expect(external).toEqual([]);
 });
}

test('empty owned workspace never inserts fictional products and ASA readiness cannot enable work',async({page})=>{
 await login(page);await open(page);await expect(page.getByRole('heading',{name:'No owned Amazon products yet'})).toBeVisible();await expect(page.getByRole('button',{name:'Save desired frequency'})).toHaveCount(0);
 await page.getByRole('button',{name:'Watchlist & history'}).click();const sub=await add(page);
 const saved=await page.evaluate(async sub=>({list:await(await fetch('/api/watchlist')).json(),readiness:await(await fetch('/api/monitoring-private/subscriptions/'+sub)).json()}),sub);
 const general={...saved.list,items:saved.list.items.map((e:{product:{context:{delivery_region:string}}})=>({...e,product:{...e.product,context:{...e.product.context,delivery_region:'GENERAL'}}}))};
 await page.route('**/api/watchlist',r=>r.fulfill({json:general}));
 await page.getByRole('button',{name:'Refresh watchlist',exact:true}).click();await expect(page.getByRole('article')).toContainText('General marketplace');
 const url='**/api/monitoring-private/subscriptions/'+sub;await page.route(url,r=>r.fulfill({json:{...saved.readiness,provider:'amazon-scraper-api',pin:null,interval_editable:false,budget_status:'BLOCKED',reasons:['RECURRING_DISABLED','AUTHORIZATION_REQUIRED','MONITORING_PAUSED','BUDGET_BLOCKED','ASA_LIVE_BLOCKED','BILLING_UNCERTAIN']}}));
 await open(page);
 await page.getByRole('button',{name:'Reload monitoring status'}).click();await expect(page.locator('.monitor-readiness')).toContainText('ASA live operations blocked');await expect(page.getByRole('button',{name:'Save desired frequency'})).toBeDisabled();
});

test('internal simulated pending/canceled history never claims delivery or sends a request',async({page})=>{
 await login(page);const writes:string[]=[];
 await page.route('**/api/notifications?limit=20',r=>r.fulfill({json:{items:['PENDING','CANCELED'].map((state,i)=>({id:`11111111-1111-4111-8111-11111111111${i}`,event_id:'22222222-2222-4222-8222-222222222222',product_id:'33333333-3333-4333-8333-333333333333',channel:'INTERNAL',state,created_at:'2000-01-01T00:00:00Z',eligible_now:state==='PENDING'}))}}));
 page.on('request',r=>{if(r.method()!=='GET')writes.push(new URL(r.url()).pathname);});await open(page);await expect(page.locator('.monitor-notifications li')).toHaveCount(2);await expect(page.locator('.monitor-notifications')).toContainText('Pending, not sent');await expect(page.locator('.monitor-notifications')).toContainText('Canceled, not sent');expect(writes).toEqual([]);
});
