/** Synthetic large read pages; actual guarded test-owner authentication over trusted HTTPS. */
import {randomBytes} from 'node:crypto';
import {spawnSync} from 'node:child_process';
import {mkdirSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {expect,test,type Page} from '@playwright/test';
import {pricePage,decisionPage,scope,sub} from './private-page-fixtures';
const root=fileURLToPath(new URL('../../',import.meta.url)),prefix='fictional-browser-ui-'+randomBytes(16).toString('hex')+'-',password=randomBytes(24).toString('base64url');let n=0;
const captures=root+'.local-operations/large-history/screenshots/';mkdirSync(captures,{recursive:true});
test.setTimeout(60000);
function fixture(action:string){const result=spawnSync(root+'.venv/Scripts/python.exe',['-B',root+'backend/tests/browser_harness.py',action,prefix],{cwd:root,encoding:'utf8',windowsHide:true});expect(result.status,'Guarded account-only test fixture').toBe(0);}
async function login(page:Page){
 await page.goto('/clair-private/');await expect(page.getByRole('heading',{name:'Sign in privately'})).toBeVisible();const email=prefix+(++n)+'@example.com';
 expect(await page.evaluate(async({email,password})=>{const c=await(await fetch('/api/browser/auth/csrf',{headers:{'X-StockTracker-CSRF':'bootstrap'}})).json();return(await fetch('/api/browser/auth/register',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':c.csrf_token},body:JSON.stringify({email,password})})).status;},{email,password})).toBe(201);
 await page.getByLabel('Email',{exact:true}).fill(email);await page.getByLabel('Password',{exact:true}).fill(password);await page.getByRole('button',{name:'Sign in',exact:true}).click();await expect(page.getByRole('button',{name:'Sign out',exact:true})).toBeVisible();
}
const otherSub='66666666-6666-4666-8666-666666666666',otherScope={...scope,stream_id:'77777777-7777-4777-8777-777777777777',pin:'110001'};
async function synthetic(page:Page,second=false){
 let failHistory=0,historyStatus=503,failDecision=0;const reads:string[]=[];
 const expires=new Date(Date.now()+14*60000).toISOString();
 const entry=(subscription_id:string,pin:string)=>({subscription_id,product:{namespace:'amazon-in',product_id:scope.asin,display_name:'Amazon India · '+scope.asin,context:{seller_id:null,condition:null,delivery_region:'PIN:'+pin},simulated:false},label:null,created_at:'2026-10-24T10:00:00Z'});
 await page.route('**/api/watchlist',r=>r.fulfill({json:{capacity:5,items:[entry(sub,scope.pin),...(second?[entry(otherSub,otherScope.pin)]:[])]}}));
 for(const id of second?[sub,otherSub]:[sub])await page.route('**/api/watchlist/'+id+'/tracking',r=>r.fulfill({json:{subscription_id:id,status:'PAUSED',paused:true,interval_seconds:3600,next_check_at:'2026-10-24T10:00:00Z'}}));
 await page.route('**/clair-private/streams',r=>r.fulfill({json:{source_origin:'NATIVE_HTTPS',automatic_monitoring:false,items:[r.request().url().includes(otherSub)?otherScope:scope]}}));
 await page.route('**/clair-private/history-pages?*',r=>{
  const cursor=new URL(r.request().url()).searchParams.get('cursor');reads.push(cursor??'latest');
  if(failHistory>0){failHistory--;return r.fulfill({status:historyStatus,json:{detail:'synthetic failure'}});}
  const older=cursor?.startsWith('older');const data=pricePage(5000,older?4801:4901,older?4900:5000);
  // A skipped sequence and an unknown check each break the visible chart.
  if(older){data.items=data.items.filter(p=>p.sequence!==4850);data.items[19]={...data.items[19],availability:'UNKNOWN',price:null,gap_reason:'UNKNOWN',observed_at:null};}
  return r.fulfill({json:{...data,...(r.request().url().includes(otherSub)?otherScope:scope),snapshot_expires_at:expires}});
 });
 const envelope={...scope,subscription_id:sub,source_origin:'NATIVE_HTTPS',automatic_monitoring:false,delivery_allowed:false,notice:'Private alert eligibility only; monitoring and external delivery remain disabled.'};
 await page.route('**/alert-preferences',r=>r.fulfill({json:{...envelope,...(r.request().url().includes(otherSub)?{...otherScope,subscription_id:otherSub}:{}),configured:false,revision:null,baseline_sequence:null,target_price:null,restock_enabled:false}}));
 await page.route('**/alert-decision-pages?*',r=>{if(failDecision>0){failDecision--;return r.fulfill({status:422,json:{detail:'expired'}});}const older=new URL(r.request().url()).searchParams.get('cursor')?.startsWith('older');return r.fulfill({json:{...decisionPage(older?4801:4901,older?4900:5000),...(r.request().url().includes(otherSub)?{...otherScope,subscription_id:otherSub}:{}),snapshot_expires_at:expires}});});
 return {reads,fail(status=503){failHistory=1;historyStatus=status;},expireDecision(){failDecision=1;}};
}
const historyNav=(page:Page)=>page.getByRole('navigation',{name:'Saved history pages'});
const decisionNav=(page:Page)=>page.getByRole('navigation',{name:'Private decision pages'});
test.beforeAll(()=>fixture('preflight'));test.afterEach(()=>fixture('cleanup'));test.afterAll(()=>fixture('finish'));
for(const mobile of [false,true])for(const theme of ['light','dark'])test(`bounded 5000 snapshot / ${mobile?'mobile':'desktop'} / ${theme}`,async({page})=>{
 await page.setViewportSize({width:mobile?390:1440,height:mobile?844:1000});await page.addInitScript(theme=>localStorage.setItem('stocktracker.theme',theme),theme);
 const external:string[]=[];page.on('request',r=>{if(new URL(r.url()).hostname!=='localhost')external.push(r.url());});const data=await synthetic(page);await login(page);
 await expect(page.getByRole('article').getByText('Unknown at last saved check',{exact:true})).toBeVisible();expect(data.reads).toEqual(['latest']);
 await page.getByLabel('Owned Amazon subscription').selectOption(sub);await expect(historyNav(page).getByText(/Checks #4901–#5000/)).toBeVisible();expect(data.reads).toEqual(['latest','latest']);
 await expect(page.getByText('Complete snapshot observations',{exact:true})).toBeVisible();await expect(page.locator('.native-extrema')).toContainText('5000');await expect(page.locator('.native-extrema')).toContainText('₹1.000001');
 await expect(page.getByRole('region',{name:'Latest saved receipt',exact:true})).toContainText('Not recorded');
 await historyNav(page).getByRole('button',{name:'Older',exact:true}).click();await expect(historyNav(page).getByText(/Checks #4801–#4900/)).toBeVisible();
 await expect(page.getByRole('region',{name:'Recorded price history',exact:true}).getByTestId('price-segment')).toHaveCount(3);await page.getByText('Observation details · 99 loaded',{exact:true}).click();
 await expect(page.getByText('Check #4801',{exact:true})).toBeVisible();await expect(page.getByText('Check #4999',{exact:true})).toHaveCount(0);await expect(page.locator('.native-extrema')).toContainText('5000');
 await page.getByLabel('Inspect saved observation').focus();await page.keyboard.press('Home');await expect(page.getByTestId('inspected-observation')).toContainText('Check #4801');
 await decisionNav(page).getByRole('button',{name:'Older',exact:true}).click();await expect(decisionNav(page)).toContainText('#4801–#4900');await expect(page.locator('.alert-decision-list > li')).toHaveCount(100);await expect(page.locator('.alert-decision-list')).not.toContainText('Observation #5000');
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);await page.screenshot({path:captures+(mobile?'mobile':'desktop')+'-'+theme+'.png',fullPage:true});
 await historyNav(page).getByRole('button',{name:'Newer',exact:true}).click();await expect(historyNav(page)).toContainText('#4901–#5000');await historyNav(page).getByRole('button',{name:'Latest',exact:true}).click();await expect(historyNav(page)).toContainText('#4901–#5000');
 expect(await page.evaluate(()=>Object.keys(localStorage))).toEqual(['stocktracker.theme']);expect(await page.evaluate(()=>Object.keys(sessionStorage))).toEqual([]);expect(external).toEqual([]);
});
test('snapshot expiry, deliberate retry and 401 clearing',async({page})=>{
 const data=await synthetic(page);await login(page);await page.getByLabel('Owned Amazon subscription').selectOption(sub);await expect(historyNav(page)).toBeVisible();
 data.fail(422);await historyNav(page).getByRole('button',{name:'Older',exact:true}).click();await expect(page.getByRole('alert').filter({hasText:'snapshot is expired or invalid'})).toBeVisible();await expect(page.getByRole('button',{name:'Sign out',exact:true})).toBeVisible();const reads=data.reads.length;await page.waitForTimeout(300);expect(data.reads).toHaveLength(reads);
 await historyNav(page).getByRole('button',{name:'Latest',exact:true}).click();await expect(page.getByRole('alert').filter({hasText:'snapshot is expired or invalid'})).toHaveCount(0);
 data.fail();await historyNav(page).getByRole('button',{name:'Older',exact:true}).click();await expect(page.getByRole('button',{name:'Retry page',exact:true})).toBeVisible();await page.getByRole('button',{name:'Retry page',exact:true}).click();await expect(historyNav(page)).toContainText('#4801–#4900');
 data.expireDecision();await decisionNav(page).getByRole('button',{name:'Older',exact:true}).click();await expect(page.locator('.alert-decisions').getByRole('alert')).toContainText('snapshot');await decisionNav(page).getByRole('button',{name:'Latest',exact:true}).click();await expect(page.locator('.alert-decisions').getByRole('alert')).toHaveCount(0);
 data.fail(401);await historyNav(page).getByRole('button',{name:'Newer',exact:true}).click();await expect(page.getByRole('heading',{name:'Sign in privately'})).toBeVisible();await expect(page.getByRole('heading',{name:'Recorded price history'})).toHaveCount(0);
});
test('decision navigation and expiry recovery preserve an unsaved exact INR draft',async({page})=>{
 const data=await synthetic(page);await login(page);await page.getByLabel('Owned Amazon subscription').selectOption(sub);await expect(decisionNav(page)).toBeVisible();
 let puts=0;page.on('request',r=>{if(r.method()==='PUT')puts++;});
 await page.getByLabel('Enable target-price eligibility').check();await page.getByLabel('Target price (INR)',{exact:true}).fill('0.000001');await page.getByLabel('Enable restock eligibility').check();
 for(const name of ['Older','Newer','Latest']){await decisionNav(page).getByRole('button',{name,exact:true}).click();await expect(decisionNav(page)).not.toHaveAttribute('aria-busy','true');await expect(page.getByLabel('Target price (INR)',{exact:true})).toHaveValue('0.000001');await expect(page.getByLabel('Enable restock eligibility')).toBeChecked();}
 data.expireDecision();await decisionNav(page).getByRole('button',{name:'Older',exact:true}).click();await expect(page.locator('.alert-decisions').getByRole('alert')).toBeVisible();await decisionNav(page).getByRole('button',{name:'Latest',exact:true}).click();await expect(page.locator('.alert-decisions').getByRole('alert')).toHaveCount(0);await expect(page.getByLabel('Target price (INR)',{exact:true})).toHaveValue('0.000001');expect(puts).toBe(0);
});
test('switching PIN contexts cancels an in-flight older page and rejects stale display',async({page})=>{
 await synthetic(page,true);await login(page);await page.getByLabel('Owned Amazon subscription').selectOption(sub);await expect(historyNav(page)).toBeVisible();
 let release:()=>void=()=>{};const held=new Promise<void>(resolve=>{release=resolve;});
 await page.route(`**/api/watchlist/${sub}/clair-private/history-pages?*`,async r=>{if(!new URL(r.request().url()).searchParams.has('cursor'))return r.fallback();await held;await r.fulfill({json:pricePage(5000,4801,4900)}).catch(()=>{});});
 const request=page.waitForRequest(r=>r.url().includes('/history-pages?')&&r.url().includes('cursor='));await historyNav(page).getByRole('button',{name:'Older',exact:true}).click();await request;
 try{await page.getByLabel('Owned Amazon subscription').selectOption(otherSub);await expect(page.locator('.native-context')).toContainText('Delivery PIN 110001');await expect(historyNav(page)).toContainText('#4901–#5000');}
 finally{release();}
 await expect(page.locator('.native-context')).toContainText('Delivery PIN 110001');await expect(historyNav(page)).toContainText('#4901–#5000');
});
