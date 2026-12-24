/** Guarded test accounts; the price receipt is an explicit synthetic UI response.
 * No real account, funding/consent approval, worker or external delivery is used. */
import { randomBytes } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { mkdirSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';

const root = fileURLToPath(new URL('../../', import.meta.url));
const prefix = 'fictional-browser-ui-' + randomBytes(16).toString('hex') + '-';
const password = randomBytes(24).toString('base64url');
const captures = root + '.local-operations/application-acceptance/screenshots/';
let sequence = 0;
test.setTimeout(90000);
function fixture(action: string) {
  const result = spawnSync(root + '.venv/Scripts/python.exe', ['-B', root + 'backend/tests/private_alert_browser_harness.py', action, prefix], { cwd: root, encoding: 'utf8', windowsHide: true });
  expect(result.status, 'Guarded test-only account graph').toBe(0);
}
async function login(page: Page) {
  await page.goto('/clair-private/');
  await expect(page.getByRole('heading', { name: 'Sign in privately' })).toBeVisible();
  const email = prefix + (++sequence) + '@example.com';
  expect(await page.evaluate(async ({ email, password }) => {
    const proof = await (await fetch('/api/browser/auth/csrf', { headers: { 'X-StockTracker-CSRF': 'bootstrap' } })).json();
    return (await fetch('/api/browser/auth/register', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': proof.csrf_token }, body: JSON.stringify({ email, password }) })).status;
  }, { email, password })).toBe(201);
  await page.getByLabel('Email', { exact: true }).fill(email);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Add product', exact: true })).toBeEnabled();
}
async function capture(page: Page, name: string) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  mkdirSync(captures, { recursive: true });
  await page.screenshot({ path: captures + name + '.png', fullPage: true });
}
test.beforeAll(() => fixture('preflight'));
test.afterEach(() => fixture('cleanup'));
test.afterAll(() => fixture('finish'));

test('private sign-in explains and enforces cooldown without silently discarding a second submission', async ({ page }) => {
  await page.clock.install();
  await page.goto('/clair-private/');
  await expect(page.getByRole('heading', { name: 'Sign in privately' })).toBeVisible();
  let attempts = 0;
  await page.route('**/api/browser/auth/login', route => { attempts++; return route.fulfill({ status: 429, headers: { 'Retry-After': '3' }, json: { detail: 'rate limited' } }); });
  await page.getByLabel('Email', { exact: true }).fill('acceptance@example.com');
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: /Try again in [1-3] seconds/ })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeDisabled();
  await page.locator('.native-login').evaluate(form => form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })));
  expect(attempts).toBe(1);
  await page.clock.fastForward(4000);
  await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeEnabled();
  expect(attempts).toBe(1);
});

for (const width of [1440, 768, 390]) for (const theme of ['dark', 'light'] as const) {
  test(`${width} ${theme}: owned watchlist → saved evidence → alert preferences → monitoring → unsent outcomes`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
    await page.addInitScript(value => localStorage.setItem('stocktracker.theme', value), theme);
    const external: string[] = [], errors: string[] = [];
    page.on('request', request => { const url = new URL(request.url()); if (url.protocol.startsWith('http') && url.hostname !== 'localhost') external.push(url.hostname); });
    page.on('pageerror', error => errors.push(error.message));
    await login(page);
    await expect(page.getByRole('heading', { name: 'Start your own collection' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'No owned Amazon subscriptions' })).toHaveCount(0);
    await page.getByRole('button', { name: 'Add product', exact: true }).click();
    await page.getByRole('button', { name: 'Amazon India', exact: true }).click();
    await page.getByLabel('Amazon.in ASIN or product URL').fill('B0GQTSHLLR');
    await page.getByLabel('Delivery PIN', { exact: true }).fill('700001');
    await page.getByRole('button', { name: 'Add to watchlist', exact: true }).click();
    await expect(page.getByRole('status').filter({ hasText: 'Product added to your watchlist.' })).toBeVisible();
    fixture('claim');
    const scope = await page.evaluate(async () => {
      const sub = (await (await fetch('/api/watchlist')).json()).items[0].subscription_id as string;
      return { sub, ...(await (await fetch(`/api/watchlist/${sub}/clair-private/streams`)).json()).items[0] as { stream_id: string; asin: string; pin: string; baseline: string } };
    });
    const row = page.getByRole('article');
    await row.getByRole('button', { name: /^Edit label for / }).click();
    await page.getByLabel('Personal label (optional)').fill('Acceptance fixture · saved evidence');
    await page.getByRole('button', { name: 'Save label', exact: true }).click();
    await expect(row).toContainText('Acceptance fixture');
    const point = { observation_id: '33333333-3333-4333-8333-333333333333', sequence: 1, availability: 'AVAILABLE', check_started_at: '2026-10-25T10:00:00Z', observed_at: '2026-10-25T10:00:01Z', check_completed_at: '2026-10-25T10:00:02Z', price: { amount: '4299', currency: 'INR' }, gap_reason: null };
    await page.route(`**/api/watchlist/${scope.sub}/clair-private/history-pages?*`, route => route.fulfill({ json: { ...scope, source_origin: 'NATIVE_HTTPS', automatic_monitoring: false, notice: 'Private saved provider receipts; not continuous monitoring or independently verified source freshness.', items: [point], extrema: { lowest: point.price, highest: point.price, price_count: 1, observation_count: 1 }, snapshot_sequence: 1, snapshot_expires_at: new Date(Date.now() + 14 * 60000).toISOString(), next_cursor: null, previous_cursor: null, latest_point: point, last_successful_point: point, last_successful_price_point: point } }));
    await row.getByRole('button', { name: /^View tracking for / }).click();
    await expect(page.getByRole('heading', { name: 'Acceptance fixture · saved evidence' })).toBeFocused();
    await expect(page.getByRole('region', { name: 'Latest saved receipt' })).toContainText('₹4,299.00');
    await expect(page.getByRole('slider', { name: 'Inspect saved observation' })).toBeDisabled();
    await expect(page.getByText('One saved price is a point, not a trend. No earlier prices are assumed.')).toBeVisible();
    await page.getByLabel('Enable target-price eligibility').check();
    await page.getByLabel('Target price (INR)', { exact: true }).fill('4200.000001');
    await page.getByLabel('Enable restock eligibility').check();
    await page.getByRole('button', { name: 'Save preferences', exact: true }).click();
    await expect(page.getByRole('region', { name: 'Private alert workspace' }).getByRole('status').filter({ hasText: 'Preferences saved' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'No alert decisions recorded', exact: true })).toBeVisible();
    await capture(page, `history-${width}-${theme}`);
    await page.getByRole('button', { name: 'Monitoring & notifications', exact: true }).click();
    await expect(page.locator('.monitor-readiness')).toContainText('Monitoring Paused');
    await expect(page.getByRole('heading', { name: 'No reviewed offline plan' })).toBeVisible();
    await page.getByLabel('Fictional scenario', { exact: true }).selectOption('UNCERTAIN_BILLING');
    await page.getByRole('button', { name: 'Run fictional dry run' }).click();
    await expect(page.locator('.monitor-dry-run')).toContainText('0 hypothetical checks');
    await expect(page.getByRole('heading', { name: 'No offline delivery records' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Notifications Not Sent', exact: true })).toBeVisible();
    await capture(page, `monitoring-${width}-${theme}`);
    await page.getByRole('link', { name: 'Skip to content' }).focus();
    await page.keyboard.press('Enter');
    await expect(page.locator('#main-content')).toBeFocused();
    expect(await page.evaluate(() => Object.keys(localStorage))).toEqual(['stocktracker.theme']);
    expect(await page.evaluate(() => Object.keys(sessionStorage))).toEqual([]);
    expect(external).toEqual([]); expect(errors).toEqual([]);
    await page.getByRole('button', { name: 'Sign out', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Sign in privately' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Acceptance fixture · saved evidence' })).toHaveCount(0);
  });
}
