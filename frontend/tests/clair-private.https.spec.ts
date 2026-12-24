/** Actual trusted HTTPS cookies; synthetic read responses are explicitly UI fixtures. */
import { randomBytes } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';
const root = fileURLToPath(new URL('../../', import.meta.url));
const prefix = 'fictional-browser-ui-' + randomBytes(16).toString('hex') + '-';
const password = randomBytes(24).toString('base64url'); let n = 0;
const sub = '11111111-1111-4111-8111-111111111111', stream = '22222222-2222-4222-8222-222222222222';
const scope = { stream_id: stream, asin: 'B0GQTSHLLR', pin: '700001', baseline: 'clair-pin-provider-receipt-v1' };
function fixture(action: string) {
  const r = spawnSync(root + '.venv/Scripts/python.exe', ['-B', root + 'backend/tests/browser_harness.py', action, prefix], { cwd: root, encoding: 'utf8', windowsHide: true });
  expect(r.status, 'Guarded account-only test fixture').toBe(0);
}
async function login(page: Page) {
  const email = prefix + (++n) + '@example.com';
  await page.goto('/clair-private/');
  await expect(page.getByRole('heading', { name: 'Sign in privately' })).toBeVisible();
  const registered = await page.evaluate(async ({ email, password }) => {
    const proof = await (await fetch('/api/browser/auth/csrf', { headers: { 'X-StockTracker-CSRF': 'bootstrap' } })).json();
    return (await fetch('/api/browser/auth/register', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': proof.csrf_token }, body: JSON.stringify({ email, password }) })).status;
  }, { email, password });
  expect(registered).toBe(201);
  await page.getByLabel('Email', { exact: true }).fill(email);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible();
}
async function syntheticReads(page: Page) {
  await page.route('**/api/watchlist', r => r.fulfill({ json: { capacity: 5, items: [{ subscription_id: sub, product: { namespace: 'amazon-in', product_id: scope.asin, display_name: 'Amazon India · '+scope.asin, context: { seller_id: null, condition: null, delivery_region: 'PIN:700001' }, simulated: false }, label: null, created_at: '2026-10-24T10:00:00Z' }] } }));
  await page.route('**/api/watchlist/'+sub+'/tracking', r => r.fulfill({ json: { subscription_id: sub, status: 'PAUSED', paused: true, interval_seconds: 3600, next_check_at: '2026-10-24T10:00:00Z' } }));
  await page.route('**/clair-private/streams', r => r.fulfill({ json: { source_origin: 'NATIVE_HTTPS', automatic_monitoring: false, items: [scope] } }));
  const points = [4400, null, 4299].map((amount, i) => ({ observation_id: `33333333-3333-4333-8333-33333333333${i}`, sequence: i+1, availability: amount === null ? 'UNKNOWN' : 'AVAILABLE', check_started_at: `2026-10-24T10:0${i}:00Z`, observed_at: amount === null ? null : `2026-10-24T10:0${i}:01Z`, check_completed_at: `2026-10-24T10:0${i}:02Z`, price: amount === null ? null : { amount: String(amount), currency: 'INR' }, gap_reason: amount === null ? 'UNKNOWN' : null }));
  await page.route('**/clair-private/history-pages?*', r => r.fulfill({ json: { ...scope, source_origin: 'NATIVE_HTTPS', automatic_monitoring: false, notice: 'Private saved provider receipts; not continuous monitoring or independently verified source freshness.', items: points, extrema: { lowest: { amount: '4299', currency: 'INR' }, highest: { amount: '4400', currency: 'INR' }, price_count: 2, observation_count: 3 }, snapshot_sequence: 3, snapshot_expires_at: new Date(Date.now()+14*60000).toISOString(), next_cursor: null, previous_cursor: null, latest_point: points[2], last_successful_point: points[2], last_successful_price_point: points[2] } }));
}
test.beforeAll(() => fixture('preflight')); test.afterEach(() => fixture('cleanup')); test.afterAll(() => fixture('finish'));
for (const mobile of [false, true]) for (const theme of ['light', 'dark']) {
  test(`private synthetic history / ${mobile ? 'mobile' : 'desktop'} / ${theme}`, async ({ page }) => {
    await page.setViewportSize(mobile ? { width: 390, height: 844 } : { width: 1440, height: 1000 });
    await page.addInitScript(value => localStorage.setItem('stocktracker.theme', value), theme);
    const external: string[] = []; page.on('request', r => { if (new URL(r.url()).hostname !== 'localhost') external.push(r.url()); });
    await syntheticReads(page); await login(page);
    await page.getByLabel('Owned Amazon subscription').selectOption(sub);
    await expect(page.getByRole('heading', { name: 'Recorded price history' })).toBeVisible();
    await expect(page.getByRole('region', { name: 'Latest saved receipt', exact: true }).getByText('\u20b94,299.00', { exact: true })).toBeVisible();
    await expect(page.locator('.native-context').getByText('Monitoring paused', { exact: true })).toBeVisible();
    await expect(page.getByRole('region', { name: 'Recorded price history', exact: true }).getByTestId('price-segment')).toHaveCount(2);
    await page.getByText('Observation details · 3 loaded').click(); await expect(page.getByText('Check #2', { exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBe(theme);
    expect(external).toEqual([]);
    expect(await page.evaluate(() => Object.keys(localStorage))).toEqual(['stocktracker.theme']);
    await page.getByRole('button', { name: 'Sign out' }).click();
    await expect(page.getByRole('heading', { name: 'Sign in privately' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Recorded price history' })).toHaveCount(0);
  });
}
test('fresh account has honest empty state and refresh uses secure cookie', async ({ page }) => {
  await login(page); await expect(page.getByRole('heading', { name: 'Start your own collection' })).toBeVisible();
  await page.reload(); await expect(page.getByRole('heading', { name: 'Start your own collection' })).toBeVisible();
  const cookies = await page.context().cookies();
  expect(cookies.some(c => c.httpOnly && c.secure && c.sameSite === 'Lax')).toBe(true);
});
test('routine session verification preserves the selected native history without rereading it', async ({ page }) => {
  let reads = 0;
  page.on('request', r => { if (r.url().includes('/clair-private/history-pages?')) reads++; });
  await syntheticReads(page); await login(page);
  await page.getByLabel('Owned Amazon subscription').selectOption(sub);
  await expect(page.getByRole('heading', { name: 'Recorded price history' })).toBeVisible();
  const prior = reads;
  const checked = page.waitForResponse(r => r.url().endsWith('/api/auth/me') && r.status() === 200);
  await page.evaluate(() => window.dispatchEvent(new Event('focus'))); await checked;
  await expect(page.getByLabel('Owned Amazon subscription')).toHaveValue(sub);
  await expect(page.getByRole('heading', { name: 'Recorded price history' })).toBeVisible();
  expect(reads).toBe(prior);
});
test('unauthenticated private API and missing CSRF cannot bypass guards', async ({ page }) => {
  await page.goto('/clair-private/');
  expect(await page.evaluate(async path => (await fetch(path)).status, `/api/watchlist/${sub}/clair-private/streams`)).toBe(401);
  await login(page);
  expect(await page.evaluate(async path => (await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })).status, `/api/watchlist/${sub}/clair-private/consent`)).toBe(403);
});
test('ordinary HTTP demo cannot serve private HTML, modules or native API paths', async ({ request }) => {
  for (const path of ['/clair-private.html','/src/private-clair/main.tsx','/@fs/'+root.replaceAll('\\','/')+'frontend/clair-private.html',`/api/watchlist/${sub}/clair-private/streams`]) {
    expect((await request.get('http://127.0.0.1:5176'+path)).status()).toBe(403);
  }
});
