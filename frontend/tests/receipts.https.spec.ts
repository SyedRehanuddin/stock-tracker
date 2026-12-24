/** Trusted HTTPS + real owner CRUD; native chart payloads below are synthetic UI fixtures. */
import { randomBytes } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { mkdirSync } from 'node:fs';
import { expect,test,type Page } from '@playwright/test';
const root=fileURLToPath(new URL('../../',import.meta.url));
const prefix='fictional-browser-ui-'+randomBytes(16).toString('hex')+'-',password=randomBytes(24).toString('base64url');let count=0;
const captures=root+'.local-operations/watchlist-history/screenshots/';mkdirSync(captures,{recursive:true});
test.setTimeout(60000);
function fixture(action:string){const r=spawnSync(root+'.venv/Scripts/python.exe',['-B',root+'backend/tests/amazon_onboarding_browser_harness.py',action,prefix],{cwd:root,encoding:'utf8',windowsHide:true});expect(r.status,'Guarded owned test-only graph').toBe(0);}
async function login(page:Page){
  await page.goto('/clair-private/');const email=prefix+(++count)+'@example.com';
  await expect(page.getByRole('heading',{name:'Sign in privately',exact:true})).toBeVisible();
  const status=await page.evaluate(async({email,password})=>{const c=await(await fetch('/api/browser/auth/csrf',{headers:{'X-StockTracker-CSRF':'bootstrap'}})).json();return(await fetch('/api/browser/auth/register',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':c.csrf_token},body:JSON.stringify({email,password})})).status;},{email,password});expect(status).toBe(201);
  await page.getByLabel('Email',{exact:true}).fill(email);await page.getByLabel('Password',{exact:true}).fill(password);await page.getByRole('button',{name:'Sign in',exact:true}).click();
  await expect(page.getByRole('button',{name:'Add product',exact:true})).toBeEnabled();
}
async function add(page:Page,pin='700001'){
  await page.getByRole('button',{name:'Add product',exact:true}).click();await page.getByRole('button',{name:'Amazon India',exact:true}).click();
  await page.getByLabel('Amazon.in ASIN or product URL').fill('B0GQTSHLLR');await page.getByLabel('Delivery PIN',{exact:true}).fill(pin);
  await page.getByRole('button',{name:'Add to watchlist',exact:true}).click();await expect(page.getByRole('status').filter({hasText:'Product added to your watchlist.'})).toBeVisible();fixture('claim');
  return await page.evaluate(async pin=>{const list=await(await fetch('/api/watchlist')).json();return list.items.find((e:{product:{context:{delivery_region:string}}})=>e.product.context.delivery_region==='PIN:'+pin).subscription_id as string;},pin);
}
async function nativeFixture(page:Page,sub:string){
  const scope=await page.evaluate(async sub=>(await(await fetch(`/api/watchlist/${sub}/clair-private/streams`)).json()).items[0] as {stream_id:string;asin:string;pin:string;baseline:string},sub);
  const items=[4400,null,4299].map((price,i)=>({observation_id:`33333333-3333-4333-8333-33333333333${i}`,sequence:i+1,availability:price===null?'UNKNOWN':'AVAILABLE',check_started_at:`2026-10-25T10:0${i}:00Z`,observed_at:price===null?null:`2026-10-25T10:0${i}:01Z`,check_completed_at:`2026-10-25T10:0${i}:02Z`,price:price===null?null:{amount:String(price),currency:'INR'},gap_reason:price===null?'UNKNOWN':null}));
  await page.route(`**/api/watchlist/${sub}/clair-private/history-pages?*`,r=>r.fulfill({json:{...scope,source_origin:'NATIVE_HTTPS',automatic_monitoring:false,notice:'Private saved provider receipts; not continuous monitoring or independently verified source freshness.',items,extrema:{lowest:{amount:'4299',currency:'INR'},highest:{amount:'4400',currency:'INR'},price_count:2,observation_count:3},snapshot_sequence:3,snapshot_expires_at:new Date(Date.now()+14*60000).toISOString(),next_cursor:null,previous_cursor:null,latest_point:items[2],last_successful_point:items[2],last_successful_price_point:items[2]}}));
}
test.beforeAll(()=>fixture('preflight'));test.afterEach(()=>fixture('cleanup'));test.afterAll(()=>fixture('finish'));

test('private watchlist creates, labels and confirms removal of exact PIN contexts without provider work',async({page})=>{
  await login(page);await add(page);await add(page,'110001');
  const first=page.getByRole('article').filter({hasText:'Delivery PIN 700001'});
  await first.getByRole('button',{name:'Edit label for Amazon India · B0GQTSHLLR'}).click();await page.getByLabel('Personal label (optional)').fill('My saved earbuds');await page.getByRole('button',{name:'Save label',exact:true}).click();
  await expect(first).toContainText('My saved earbuds');
  await first.getByRole('button',{name:'Remove Amazon India · B0GQTSHLLR',exact:true}).click();await expect(page.getByRole('dialog')).toContainText('Delivery PIN 700001');
  await page.getByRole('button',{name:'Keep product',exact:true}).click();await expect(page.getByRole('article')).toHaveCount(2);
  await first.getByRole('button',{name:'Remove Amazon India · B0GQTSHLLR',exact:true}).click();await page.getByRole('button',{name:'Remove from watchlist',exact:true}).click();
  await expect(page.getByRole('article')).toHaveCount(1);await expect(page.getByRole('article')).toContainText('Delivery PIN 110001');
  fixture('claim');
});

for(const [name,width,theme] of [['desktop-dark',1440,'dark'],['mobile-light',390,'light']] as const){
  test(`${name}: saved price, chart inspection, gaps and context switching`,async({page})=>{
    await page.setViewportSize({width,height:1000});await page.addInitScript(t=>localStorage.setItem('stocktracker.theme',t),theme);
    const external:string[]=[];page.on('request',r=>{if(new URL(r.url()).hostname!=='localhost')external.push(r.url());});
    await login(page);const sub=await add(page);const other=await add(page,'110001');await nativeFixture(page,sub);
    await page.getByRole('button',{name:'Refresh watchlist',exact:true}).click();
    await expect(page.getByRole('article').filter({hasText:'Delivery PIN 700001'})).toContainText('₹4,299.00');
    await page.getByLabel('Owned Amazon subscription').selectOption(sub);
    await expect(page.getByRole('heading',{name:'Recorded price history',exact:true})).toBeVisible();
    await expect(page.getByTestId('price-segment')).toHaveCount(2);
    const slider=page.getByRole('slider',{name:'Inspect saved observation'});await slider.focus();await slider.press('Home');await expect(page.getByTestId('inspected-observation')).toContainText('Check #1');
    await slider.press('ArrowRight');await expect(page.getByTestId('inspected-observation')).toContainText('Unknown');await expect(page.getByTestId('inspected-observation')).toContainText('Not recorded');
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    await page.screenshot({path:captures+name+'-history.png',fullPage:true});
    await page.getByLabel('Owned Amazon subscription').selectOption(other);await expect(page.getByRole('heading',{name:'No saved observations',exact:true})).toBeVisible();
    await expect(page.getByTestId('inspected-observation')).toHaveCount(0);
    expect(external).toEqual([]);expect(await page.evaluate(()=>Object.keys(localStorage))).toEqual(['stocktracker.theme']);
  });
}

test('GENERAL entries never query Clair receipts or masquerade as a delivery PIN',async({page})=>{
  await login(page);
  const sub='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';let reads=0;
  await page.route('**/api/watchlist',r=>r.fulfill({json:{capacity:5,items:[{subscription_id:sub,label:null,created_at:'2026-10-25T10:00:00Z',product:{namespace:'amazon-in',product_id:'B0GQTSHLLR',display_name:'Amazon India · B0GQTSHLLR',simulated:false,context:{seller_id:null,condition:null,delivery_region:'GENERAL'}}}]}}));
  await page.route('**/api/watchlist/'+sub+'/tracking',r=>r.fulfill({json:{subscription_id:sub,status:'PAUSED',paused:true,interval_seconds:3600,next_check_at:'2026-10-25T10:00:00Z'}}));
  page.on('request',r=>{if(r.url().includes('/clair-private/streams')||r.url().includes('/clair-private/history-pages?'))reads++;});
  await page.getByRole('button',{name:'Refresh watchlist',exact:true}).click();
  await expect(page.getByRole('article')).toContainText('General marketplace · Delivery unverified');
  await expect(page.getByRole('article')).toContainText('ASA live operations paused');
  expect(reads).toBe(0);
});

test('failed private history has a deliberate retry and expired session removes private data',async({page})=>{
  await login(page);const sub=await add(page);
  await page.route(`**/api/watchlist/${sub}/clair-private/history-pages?*`,r=>r.fulfill({status:503,json:{detail:'unavailable'}}));
  await page.getByLabel('Owned Amazon subscription').selectOption(sub);await expect(page.getByRole('heading',{name:'Saved history could not load'})).toBeVisible();
  await nativeFixture(page,sub);await page.getByRole('button',{name:'Retry saved history',exact:true}).click();await expect(page.getByRole('heading',{name:'Recorded price history'})).toBeVisible();
  await page.route(`**/api/watchlist/${sub}/clair-private/history-pages?*`,r=>r.fulfill({status:401,json:{detail:'expired'}}));
  await page.getByRole('button',{name:'Reload saved history',exact:true}).click();await expect(page.getByRole('heading',{name:'Sign in privately'})).toBeVisible();await expect(page.getByRole('heading',{name:'Recorded price history'})).toHaveCount(0);
});


test('long labels wrap on mobile and history navigation places keyboard focus',async({page})=>{
  await page.setViewportSize({width:390,height:844});await login(page);await add(page);
  const row=page.getByRole('article');
  await row.getByRole('button',{name:/^Edit label for Amazon India/}).click();
  await page.getByLabel('Personal label (optional)').fill('A'.repeat(120));await page.getByRole('button',{name:'Save label',exact:true}).click();
  await row.getByRole('button',{name:/^View tracking for Amazon India/}).click();
  await expect(page.getByRole('heading',{name:'A'.repeat(120),exact:true})).toBeFocused();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.getByRole('button',{name:'Back to watchlist',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Your watchlist',exact:true})).toBeFocused();
});
