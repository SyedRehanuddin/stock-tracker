import { expect, test, type Page } from '@playwright/test';

const secure = 'https://localhost:5999', id = '11111111-2222-4333-8444-555555555551', alone = id.replace(/1$/, '2'), amazon = 'B0GQTSHLLR', flipkart = 'itm6e0713f41715b-ACCHHYDBRWKWFUFN', long = 'Kurzbezeichnungsunabhängigkeitserklärung'.repeat(3);
const now = new Date().toISOString(), day = (n: number) => new Date(Date.now() - n * 86_400_000).toISOString();
const product = { id, asin: amazon, url: '', name: 'OnePlus Nord Buds 4 Pro E518A', image_url: null, price: '1000.00', list_price: null, available: true, rating: null, ratings_count: null, checked_at: now, failed_checks: 0, lowest: '900.00', highest: '1200.00', pin: '700001', target: '950.00', share: null, shops: [] as object[] };
const at = (asin: string, price: string | null, more = {}) => ({ asin, url: '', price, list_price: null, available: price !== null, checked_at: now, failed_checks: 0, fresh: true, chosen: [], ...more });
const pair = { ...product, asin: flipkart, price: '900.00', shops: [at(amazon, '1000.00'), at(flipkart, '900.00', { chosen: [['Colour', 'Onion pink']] })] };
const found = { asin: flipkart, url: '', name: 'OnePlus Nord Buds 4 Pro (Black)', image_url: null, price: '900.00', available: true, chosen: [['Colour', 'Onion pink']], doubts: [] as string[], followed: false };
const points = (...prices: (number | null)[]) => prices.map((price, index) => ({ checked_at: day(prices.length - 1 - index), price: price === null ? null : String(price), available: price !== null }));
const lines = [{ asin: amazon, points: points(1100, 1100, 1200, 1000, 1000, 1000) }, { asin: flipkart, points: points(1150, 1050, 1050, null, 950, 900) }];
const details = { checked_at: now, photos: [], features: [], specs: [], stars: null, bought: null, rank: null, seller: 'Clicktech', sellers: 1, delivery: [], options: [], source: amazon, more: null, good_price: { kind: 'early', days: 5, days_needed: 14, usual: null, lowest: null, highest: null, list_price_seen: null, target: null, target_days: null } };

async function member(page: Page, baseURL: string, { items = [{ ...product }] as object[], match = found as object, slow = 0 } = {}) {
  const asked: [string, string, unknown][] = [], list = [...items];
  await page.route(secure + '/**', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, method = request.method(), reply = (json: unknown, code = 200) => route.fulfill({ status: code, json: json as object });
    if (!path.startsWith('/api/')) { const file = await fetch(baseURL + path + url.search); return route.fulfill({ status: file.status, contentType: file.headers.get('content-type') ?? undefined, body: Buffer.from(await file.arrayBuffer()) }); }
    if (path.endsWith('/csrf')) return reply({ csrf_token: 'proof' });
    if (path === '/api/auth/me') return reply({ id, email: 'someone@example.com', role: 'MEMBER', status: 'ACTIVE', created_at: '2026-10-19T10:00:00Z' });
    if (path.startsWith('/api/tracker/shared/')) return reply({ product: pair, points: points(1100, 1050, 1050, 1000, 950, 900), details, lines });
    if (method !== 'GET') asked.push([method, path.split('/').slice(5).join('/'), request.postDataJSON()]);
    if (path.endsWith('/shops/find')) { await new Promise(done => setTimeout(done, slow)); return request.postDataJSON().product.includes('amazon') ? reply({ detail: 'That is another Amazon link. Paste the one from Flipkart.' }, 422) : reply(match); }
    if (path.endsWith('/shops')) { if (method === 'GET') return reply(lines); list.splice(0, list.length, pair); return reply(pair); }
    if (path.includes('/shops/')) { list[0] = path.endsWith(amazon) ? { ...pair, shops: [], pin: null } : { ...product }; return reply(list[0]); }
    if (path.endsWith('/history')) return reply(points(1100, 1050, 1050, 1000, 950, 900));
    if (path.endsWith('/details')) return reply(details);
    if (path.endsWith('/bought')) return reply(method === 'GET' ? [] : { id: alone, asin: amazon, url: '', name: product.name, image_url: null, paid: '1000.00', bought_at: now, usual: null, lowest: null, highest: null, days: 5, price: '1000.00', available: true, checked_at: now, follow_until: null });
    return reply({ items: list, capacity: 5, telegram_linked: true });
  });
  return asked;
}
const fits = async (page: Page) => { for (const width of [1512, 768, 390, 320]) { await page.setViewportSize({ width, height: 800 }); await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0); } };
const section = (page: Page) => page.locator('.compare');

test('the second shop is looked up, confirmed and joined', async ({ page, baseURL }) => {
  const asked = await member(page, baseURL!, { items: [{ ...product }, { ...product, id: alone, asin: flipkart, name: 'By itself' }], match: { ...found, followed: true } });
  await page.goto(`${secure}/#/products/${id}`);
  await expect(section(page).getByRole('heading')).toHaveText('Is it cheaper on Flipkart?');
  await expect(section(page).getByRole('link', { name: 'Search for it on Flipkart' })).toHaveAttribute('href', 'https://www.flipkart.com/search?q=OnePlus%20Nord%20Buds%204%20Pro%20E518A');
  await page.getByLabel('Flipkart link').fill('https://www.amazon.in/dp/B0GQTSHLLX'); await page.getByRole('button', { name: 'Look it up' }).click();
  await expect(section(page).getByRole('alert')).toHaveText('That is another Amazon link. Paste the one from Flipkart.');
  await page.getByLabel('Flipkart link').fill('https://dl.flipkart.com/s/abc'); await page.getByLabel('Flipkart link').press('Enter');
  await expect(page.getByRole('heading', { name: 'Is this the same product?' })).toBeFocused();
  await expect(section(page).locator('.match-price')).toHaveText(['₹1,000', '₹900']); await expect(section(page)).toContainText('Colour: Onion pink'); await expect(section(page)).toContainText('frees a place on your list');
  await fits(page);
  await page.getByRole('button', { name: 'Yes, compare them' }).click();
  await expect(page.getByRole('heading', { name: 'Amazon or Flipkart?' })).toBeFocused();
  await expect(section(page).locator('.worth-words')).toHaveText('₹100 cheaper at Flipkart.');
  expect(asked.slice(1)).toEqual([['POST', 'shops/find', { product: 'https://dl.flipkart.com/s/abc' }], ['POST', 'shops', { asin: flipkart }]]);
  await page.goto(secure + '/#/products');
  await expect(page.locator('.strip')).toHaveCount(1); await expect(page.locator('.strip-price')).toContainText('at Flipkart');
});
test('a different version is warned about, and saying no starts again', async ({ page, baseURL }) => {
  const asked = await member(page, baseURL!, { match: { ...found, name: long, available: false, price: null, doubts: ['Amazon says 128 GB, Flipkart says 256 GB.', long] }, slow: 300 });
  await page.goto(`${secure}/#/products/${id}`);
  await page.getByLabel('Flipkart link').fill('https://dl.flipkart.com/s/abc'); await page.getByRole('button', { name: 'Look it up' }).click();
  await expect(page.getByText('Reading the product. This can take a minute.')).toBeVisible();
  await expect(page.getByText('These may be two different products.')).toBeVisible(); await expect(page.getByText('Amazon says 128 GB, Flipkart says 256 GB.')).toBeVisible();
  await expect(section(page).locator('.match-price')).toHaveText(['₹1,000', 'Sold out']);
  await fits(page);
  await page.getByRole('button', { name: 'No, try another link' }).click();
  await expect(page.getByLabel('Flipkart link')).toBeFocused(); await expect(page.getByLabel('Flipkart link')).toHaveValue(''); expect(asked.length).toBe(1);
});
test('both prices, both lines and the PIN note of a compared product', async ({ page, baseURL }) => {
  await member(page, baseURL!, { items: [pair] });
  await page.goto(`${secure}/#/products/${id}`);
  await expect(page.locator('.one-detail')).toHaveText('It is ₹50 below your target. ₹100 cheaper at Flipkart than at Amazon.');
  await expect(page.locator('.one-tools').getByRole('link')).toHaveAttribute('href', /flipkart\.com.*pid=ACCHHYDBRWKWFUFN/);
  await expect(section(page).locator('.at-price')).toHaveText(['₹1,000', '₹900']); await expect(section(page).locator('[data-best] h3')).toHaveText(/Flipkart/);
  await expect(section(page)).toContainText('Your PIN code is only checked at Amazon.'); await expect(page.locator('.line-form')).toContainText('Flipkart’s can’t be checked that way.');
  await expect(page.locator('.graph-line')).toHaveCount(3); await expect(page.locator('.graph-shops li')).toHaveText(['Amazon', 'Flipkart']);
  const graph = page.locator('.graph svg'); await graph.focus(); await graph.press('End'); await expect(page.locator('.graph-read')).toContainText('Amazon ₹1,000, Flipkart ₹900');
  await graph.press('ArrowLeft'); await graph.press('ArrowLeft'); await expect(page.locator('.graph-read')).toContainText('Flipkart sold out');
  await page.getByText('Every price change').click(); await expect(page.locator('.graph-table th')).toHaveText(['From', 'Amazon', 'Flipkart']);
  await fits(page);
});
test('one shop can go, after a question', async ({ page, baseURL }) => {
  const asked = await member(page, baseURL!, { items: [pair] });
  await page.goto(`${secure}/#/products/${id}`);
  const first = section(page).locator('.at').first(); await first.getByRole('button', { name: 'Stop following it here' }).click();
  await expect(first).toContainText('Flipkart stays, with your target. Your PIN code goes'); await expect(first.getByRole('button', { name: 'Keep both' })).toBeFocused(); await fits(page);
  await first.getByRole('button', { name: 'Yes, stop' }).click();
  await expect(section(page).getByRole('heading', { level: 2 })).toHaveText('Is it cheaper on Amazon?'); await expect(page.locator('.line-form')).toHaveCount(0);
  expect(asked).toEqual([['DELETE', 'shops/' + amazon, expect.anything()]]);
});
test('buying asks at which shop', async ({ page, baseURL }) => {
  const asked = await member(page, baseURL!, { items: [pair] });
  await page.goto(`${secure}/#/products/${id}`);
  await page.locator('.buy').getByRole('button', { name: 'I bought it' }).click();
  await expect(page.getByLabel('Flipkart', { exact: true })).toBeChecked(); await expect(page.getByLabel('What did you pay?')).toHaveValue('900');
  await page.getByLabel('Amazon', { exact: true }).check(); await expect(page.getByLabel('What did you pay?')).toHaveValue('1,000');
  await page.locator('.paid-form').getByRole('button', { name: 'I bought it' }).click();
  await expect(page).toHaveURL(/#\/bought$/); expect(asked).toEqual([['POST', 'bought', { paid: '1000', asin: amazon }]]);
});
test('a public page and the demo show both shops, without buttons to change them', async ({ page, baseURL }) => {
  await member(page, baseURL!, { items: [pair] });
  await page.goto(`${secure}/p/AbcdefghijkLmnopqrstuv`);
  await expect(section(page).locator('.at-price')).toHaveText(['₹1,000', '₹900']); await expect(page.locator('.one-tools').getByRole('link')).toHaveText('Open on Flipkart'); await expect(section(page).getByRole('button')).toHaveCount(0); await fits(page);
  await page.goto(baseURL! + '/#/demo/keyboard');
  await expect(section(page).locator('.worth-words')).toHaveText('The same price at both.'); await expect(section(page).getByRole('button')).toHaveCount(0);
  await page.goto(baseURL! + '/#/demo/watch'); await expect(page.locator('.worth')).toBeVisible(); await expect(section(page)).toHaveCount(0);
});
