/** UI payloads here are explicitly synthetic. Real local HTTPS authentication stays intact. */
import { randomBytes } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';

const root = fileURLToPath(new URL('../../', import.meta.url));
const prefix = 'fictional-browser-ui-' + randomBytes(16).toString('hex') + '-';
const password = randomBytes(24).toString('base64url'); let n = 0;
const sub = '11111111-1111-4111-8111-111111111111';
const scope = { stream_id: '22222222-2222-4222-8222-222222222222', asin: 'B0GQTSHLLR', pin: '700001', baseline: 'clair-pin-provider-receipt-v1' };
const captures = root + '.local-operations/product-presentation/screenshots/';
mkdirSync(captures, { recursive: true });
test.setTimeout(60000);
function fixture(action: string) {
  const r = spawnSync(root + '.venv/Scripts/python.exe', ['-B', root + 'backend/tests/browser_harness.py', action, prefix], { cwd: root, encoding: 'utf8', windowsHide: true });
  expect(r.status, 'Guarded account-only fixture').toBe(0);
}
async function login(page: Page) {
  const email = prefix + (++n) + '@example.com';
  await page.goto('/clair-private/');
  // Wait for initial session/CSRF bootstrap before a separate registration proof.
  await expect(page.getByRole('heading', { name: 'Sign in privately', exact: true })).toBeVisible();
  const status = await page.evaluate(async ({ email, password }) => {
    const proof = await (await fetch('/api/browser/auth/csrf', { headers: { 'X-StockTracker-CSRF': 'bootstrap' } })).json();
    return (await fetch('/api/browser/auth/register', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': proof.csrf_token }, body: JSON.stringify({ email, password }) })).status;
  }, { email, password });
  expect(status).toBe(201);
  await page.getByLabel('Email', { exact: true }).fill(email);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Sign out', exact: true })).toBeVisible();
}
async function syntheticMetadata(page: Page, unknown = false, empty = false) {
  await page.route('**/api/watchlist', r => r.fulfill({ json: { capacity: 5, items: [{ subscription_id: sub, label: 'My personal collection label', created_at: '2026-10-24T10:00:00Z', product: { namespace: 'amazon-in', product_id: scope.asin, display_name: 'Amazon India · ' + scope.asin, simulated: false, context: { seller_id: null, condition: null, delivery_region: 'PIN:700001' } } }] } }));
  await page.route('**/api/watchlist/' + sub + '/tracking', r => r.fulfill({ json: { subscription_id: sub, status: 'PAUSED', paused: true, interval_seconds: 3600, next_check_at: '2026-10-24T10:00:00Z' } }));
  await page.route('**/clair-private/streams', r => r.fulfill({ json: { source_origin: 'NATIVE_HTTPS', automatic_monitoring: false, items: [scope] } }));
  const priced = { observation_id: '33333333-3333-4333-8333-333333333331', sequence: 1, availability: 'AVAILABLE', check_started_at: '2026-10-25T10:00:00Z', check_completed_at: '2026-10-25T10:00:02Z', observed_at: '2026-10-25T10:00:01Z', price: { amount: '4299', currency: 'INR' }, gap_reason: null };
  const gap = { ...priced, observation_id: '33333333-3333-4333-8333-333333333332', sequence: 2, availability: 'UNKNOWN', check_started_at: '2026-10-25T11:00:00Z', check_completed_at: '2026-10-25T11:00:02Z', observed_at: null, price: null, gap_reason: 'UNKNOWN' };
  const items = empty ? [] : unknown ? [priced, gap] : [priced];
  await page.route('**/clair-private/history-pages?*', r => r.fulfill({ json: { ...scope, source_origin: 'NATIVE_HTTPS', automatic_monitoring: false, notice: 'Private saved provider receipts; not continuous monitoring or independently verified source freshness.', items, extrema: { lowest: empty ? null : priced.price, highest: empty ? null : priced.price, price_count: empty ? 0 : 1, observation_count: items.length }, latest_point: items.at(-1) ?? null, last_successful_point: empty ? null : priced, last_successful_price_point: empty ? null : priced, snapshot_sequence: items.length, snapshot_expires_at: new Date(Date.now() + 14 * 60000).toISOString(), next_cursor: null, previous_cursor: null,
    // Adversarial unexpected fields must never become permission to display source metadata.
    title: 'UNAUTHORIZED SOURCE TITLE', image_url: 'https://example.invalid/never-fetch.jpg', rating: '4.9', ratings_count: 9999, reference_price: { amount: '999999', currency: 'INR' } } }));
}
test.beforeAll(() => fixture('preflight'));
test.afterEach(() => fixture('cleanup'));
test.afterAll(() => fixture('finish'));

for (const theme of ['dark', 'light']) for (const width of [1440, 768, 390]) {
  test(`${theme} ${width}: private product metadata is honest, responsive and never fetched`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1000 });
    await page.addInitScript(t => localStorage.setItem('stocktracker.theme', t), theme);
    const external: string[] = []; page.on('request', r => { if (new URL(r.url()).hostname !== 'localhost') external.push(r.url()); });
    await syntheticMetadata(page); await login(page);
    await expect(page.getByRole('article')).toContainText('Photo unavailable');
    await page.getByLabel('Owned Amazon subscription').selectOption(sub);
    await expect(page.getByRole('heading', { name: 'My personal collection label', exact: true })).toBeFocused();
    const receipt = page.getByRole('region', { name: 'Latest saved receipt', exact: true });
    await expect(receipt).toContainText('₹4,299.00'); await expect(receipt).toContainText('Available at the saved check');
    await expect(receipt).toContainText('source freshness unverified');
    const metadata = page.getByRole('region', { name: 'Product metadata and permissions' });
    await expect(metadata).toContainText('Reference price'); await expect(metadata).toContainText('Not available for display');
    await expect(metadata).toContainText('Written reviews'); await expect(metadata).toContainText('Not supplied separately');
    await expect(page.locator('.native-extrema')).toContainText('Lowest tracked');
    await expect(page.locator('.native-context')).toContainText('Source title unavailable for display');
    await expect(page.getByText('UNAUTHORIZED SOURCE TITLE', { exact: true })).toHaveCount(0);
    await expect(page.locator('img')).toHaveCount(0); expect(external).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: captures + `metadata-${theme}-${width}.png`, fullPage: true });
    expect(await page.evaluate(() => Object.keys(localStorage))).toEqual(['stocktracker.theme']);
    expect(await page.evaluate(() => Object.keys(sessionStorage))).toEqual([]);
  });
}
test('latest UNKNOWN never relabels the prior successful price or metadata as current', async ({ page }) => {
  await syntheticMetadata(page, true); await login(page); await page.getByLabel('Owned Amazon subscription').selectOption(sub);
  const receipt = page.getByRole('region', { name: 'Latest saved receipt', exact: true });
  await expect(receipt).toContainText('Not recorded'); await expect(receipt).toContainText('Unknown at the saved check');
  await expect(receipt).toContainText('Last successful saved price');
  await expect(page.getByTestId('price-segment')).toHaveCount(1);
});
test('empty native product has no price, reference, rating or fabricated history', async ({ page }) => {
  await syntheticMetadata(page, false, true); await login(page); await page.getByLabel('Owned Amazon subscription').selectOption(sub);
  await expect(page.getByRole('heading', { name: 'No saved observations', exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Latest saved receipt', exact: true })).toContainText('No saved observation yet');
  await expect(page.getByText('₹4,299.00', { exact: true })).toHaveCount(0);
  await expect(page.getByTestId('price-segment')).toHaveCount(0);
});
