import { expect, test, type Page } from '@playwright/test';

const secure = 'https://localhost:5999', id = '11111111-2222-4333-8444-555555555551';
const long = 'Kurzbezeichnungsunabhängigkeitserklärung'.repeat(4);
const product = { id, asin: 'B0GQTSHLLR', url: '', name: 'OnePlus Nord Buds 4 Pro E518A', image_url: null, price: '4599.00', list_price: '9999.00', available: true, rating: '4.2', ratings_count: 3227, checked_at: '2026-12-23T16:14:44Z', failed_checks: 0, lowest: '4299.00', highest: '4999.00', pin: null, target: '4099.00' };
const good = { kind: 'low', days: 40, days_needed: 14, usual: '4799.00', lowest: '4299.00', highest: '4999.00', list_price_seen: false };
const nothing = { checked_at: null, photos: [], features: [], specs: [], stars: null, bought: null, rank: null, seller: null, sellers: null, delivery: [], options: [], brand: null, path: [], good_price: { ...good, kind: 'none', days: 0, usual: null, lowest: null, highest: null, list_price_seen: null } };
const full = { ...nothing, checked_at: product.checked_at, photos: ['a', 'b', 'gone'].map(name => `https://m.media-amazon.com/images/I/${name}._SL1500_.jpg`), features: ['Loud', long], specs: [...Array.from({ length: 11 }, (_, n) => [`Name ${n}`, `Value ${n}`]), [long, long]],
  stars: [1, 0, 0, 0, 3], bought: 6000, rank: { place: 21, name: 'In-Ear Headphones' }, seller: long, sellers: 3, delivery: ['FREE delivery'], options: [{ asin: 'B0GQTNXDYM', name: 'Radiant Gray' }, { asin: 'B0GQTSHLLR', name: 'Raven Black' }, { asin: 'B0GQTNXDYX', name: long }], good_price: good };
const change = { kind: 'price', at: '2026-12-23T10:00:00Z', product_id: id, name: product.name, before: '4799.00', after: '4599.00', seller_before: null, seller: null, text: null, status: null };
const changes = [change, { ...change, kind: 'seller', before: null, after: null, seller_before: 'Shop A', seller: long }, { ...change, kind: 'alert', at: '2026-12-22T10:00:00Z', product_id: null, name: 'Old thing', before: null, after: null, text: 'Back in stock', status: 'waiting' }];

/** The pages need https, so they are served on a pretend secure address with a pretend server behind it. */
async function member(page: Page, baseURL: string, { details = full as object, updates = changes as object[], status = 200, item = product as object } = {}) {
  const added: string[] = [];
  await page.route('https://m.media-amazon.com/**', route => route.request().url().includes('gone') ? route.fulfill({ status: 404 }) : route.fulfill({ contentType: 'image/svg+xml', headers: { 'access-control-allow-origin': '*' }, body: '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200"><rect width="300" height="200" fill="teal"/></svg>' }));
  await page.route(secure + '/**', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, reply = (json: unknown, code = 200) => route.fulfill({ status: code, json: json as object });
    if (!path.startsWith('/api/')) { const file = await fetch(baseURL + path + url.search); return route.fulfill({ status: file.status, contentType: file.headers.get('content-type') ?? undefined, body: Buffer.from(await file.arrayBuffer()) }); }
    if (path.endsWith('/csrf')) return reply({ csrf_token: 'proof' });
    if (path === '/api/auth/me') return reply({ id, email: 'someone@example.com', role: 'MEMBER', status: 'ACTIVE', created_at: '2026-10-19T10:00:00Z' });
    if (path.endsWith('/history')) return reply([{ checked_at: '2026-12-22T10:00:00Z', price: '4799.00', available: true }, { checked_at: '2026-12-23T10:00:00Z', price: '4599.00', available: true }]);
    if (path.endsWith('/details')) return reply(status === 200 ? details : {}, status);
    if (path.endsWith('/updates')) return reply(updates);
    if (request.method() === 'POST') { const asin = request.postDataJSON().product as string; added.push(asin); return added.length > 1 ? reply({ detail: 'You can watch up to 5 products. Remove one first.' }, 409) : reply({ ...product, id: id.replace(/1$/, '2'), asin, name: null, target: null }, 201); }
    return reply({ items: [item], capacity: 5, telegram_linked: true });
  });
  return added;
}
const fits = async (page: Page, width: number) => { await page.evaluate(() => document.fonts.ready); expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width); };

test('full product page: price answer, photos, buyers and other versions', async ({ page, baseURL }) => {
  const added = await member(page, baseURL!);
  await page.goto(`${secure}/#/products/${id}`);
  await expect(page.locator('.worth-words')).toHaveText('Less than usual.');
  await expect(page.getByText('It never cost that much in our 40 days of checks.')).toBeVisible();
  await page.locator('.gallery').scrollIntoViewIfNeeded();
  await expect(page.locator('.gallery-small button')).toHaveCount(2); // The photo that does not load is left out.
  await page.getByRole('button', { name: 'Photo 2' }).click();
  await expect(page.getByRole('img', { name: /photo 2 of 2/ })).toBeVisible();
  await expect(page.locator('.stars li').first()).toContainText('75%');
  await expect(page.getByText('It is number 21 in In-Ear Headphones on Amazon.')).toBeVisible();
  await expect(page.locator('.specs dt:visible')).toHaveCount(8);
  await page.getByText('4 more').click();
  await expect(page.locator('.specs dt:visible')).toHaveCount(12);
  await page.getByRole('button', { name: 'Watch Radiant Gray too' }).click();
  await expect(page.locator('.options').getByRole('link', { name: 'Open it' })).toHaveAttribute('href', '#/products/' + id.replace(/1$/, '2'));
  await page.locator('.options button').click();
  await expect(page.getByRole('alert')).toHaveText('You can watch up to 5 products. Remove one first.');
  expect(added).toEqual(['B0GQTNXDYM', 'B0GQTNXDYX']);
});
test('a shop that sends only pictures never fills the page with one of them', async ({ page, baseURL }) => {
  test.setTimeout(90_000);
  const only = { ...nothing, checked_at: product.checked_at, photos: ['tall', 'wide', 'small'].map(name => `https://m.media-amazon.com/images/I/${name}._SL1500_.jpg`) }, sizes: Record<string, [number, number]> = { tall: [300, 4000], wide: [4000, 300], small: [40, 40] };
  const unrated = { ...product, rating: null, ratings_count: null, list_price: null }, flipkart = { ...unrated, asin: 'itm0123456789abc', url: 'https://www.flipkart.com/product/p/itm0123456789abc' };
  for (const [item, more, beside] of [[product, {}, 'Buyer ratings'], [flipkart, { seller: 'Clicktech', sellers: 1 }, 'Seller and delivery'], [flipkart, {}, 'Photos'], [unrated, { specs: [['Colour', 'Silver']] }, 'Specifications'], [flipkart, { features: ['One line'] }, 'About this product'], [flipkart, { about: 'Functioning silently, this mouse helps you to work.' }, 'About this product'], [product, { seller: 'Clicktech' }, 'Seller and delivery']] as const) {
    await page.unrouteAll();
    await member(page, baseURL!, { item, details: { ...only, source: item.asin, ...more } });
    await page.route('https://m.media-amazon.com/**', route => { const [width, height] = sizes[/(\w+)\._SL/.exec(route.request().url())![1]]; return route.fulfill({ contentType: 'image/svg+xml', headers: { 'access-control-allow-origin': '*' }, body: `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"><rect width="${width}" height="${height}" fill="teal"/></svg>` }); });
    for (const [width, height] of [[1512, 777], [2560, 1000], [844, 390], [390, 664]]) {
      await page.setViewportSize({ width, height });
      await page.goto('about:blank'); await page.goto(`${secure}/#/products/${id}`);
      await expect(page.locator('.full').getByRole('heading', { name: beside })).toBeVisible();
      for (const photo of [1, 2, 3]) {
        await page.getByRole('button', { name: `Photo ${photo}` }).click();
        await expect.poll(() => page.locator('.gallery-big').evaluate(big => (big as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
        const big = (await page.locator('.gallery-big').boundingBox())!;
        expect(big.height, `${beside} ${width} by ${height}, photo ${photo}`).toBeLessThanOrEqual(Math.max(341, height * 0.77));
        expect(big.width).toBeLessThanOrEqual(width > 760 ? width / 2 : width);
      }
      await fits(page, width);
    }
  }
});
test('a product without details yet, and a server that cannot send them', async ({ page, baseURL }) => {
  await member(page, baseURL!, { details: nothing });
  await page.goto(`${secure}/#/products/${id}`);
  await expect(page.getByText('They will be here after the next check.')).toBeVisible();
  await expect(page.locator('.worth-words')).toHaveText('No price right now.');
  await page.unrouteAll(); await member(page, baseURL!, { status: 500 });
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Price history' })).toBeVisible();
  await expect(page.locator('.full .notice')).toBeVisible();
  await expect(page.getByRole('slider').first()).toBeVisible();
});
test('updates: every change, by kind', async ({ page, baseURL }) => {
  await member(page, baseURL!);
  await page.goto(secure + '/#/products');
  await page.getByLabel('Main').getByRole('link', { name: 'Updates' }).click();
  await expect(page.locator('.news li')).toHaveCount(3);
  await expect(page.getByText('Fell from ₹4,799 to ₹4,599')).toBeVisible();
  await page.getByRole('button', { name: 'Messages' }).click();
  await expect(page.locator('.news strong')).toHaveText(['Message waiting to be sent: it is back in stock']);
  await page.getByRole('button', { name: 'Prices and stock' }).click();
  await page.locator('.news a').click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('OnePlus Nord Buds 4 Pro E518A');
});
test('updates: nothing yet', async ({ page, baseURL }) => {
  await member(page, baseURL!, { updates: [] });
  await page.goto(secure + '/#/updates');
  await expect(page.getByText('No price has changed since you added your products.')).toBeVisible();
});
for (const width of [320, 768, 1440]) test(`awkward names and values fit at ${width}`, async ({ page, baseURL }) => {
  await page.setViewportSize({ width, height: 800 });
  await member(page, baseURL!);
  await page.goto(`${secure}/#/products/${id}`);
  await page.getByText('4 more').click();
  await fits(page, width);
  await page.goto(secure + '/#/updates');
  await expect(page.locator('.news li')).toHaveCount(3);
  await fits(page, width);
});
test('demo: details and updates', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await page.goto('/#/demo/keyboard');
  await expect(page.locator('.worth:not(.compare) .worth-words')).toHaveText('Less than usual.');
  await fits(page, 320);
  await page.getByLabel('Main').getByRole('link', { name: 'Updates' }).click();
  await expect(page.locator('.news li').first()).toBeVisible();
  await fits(page, 320);
});
