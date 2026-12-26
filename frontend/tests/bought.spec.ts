import { expect, test, type Page } from '@playwright/test';

const secure = 'https://localhost:5999', id = '11111111-2222-4333-8444-555555555551', other = id.replace(/1$/, '2'), long = 'Kurzbezeichnungsunabhängigkeitserklärung'.repeat(3);
const product = { id, asin: 'B0GQTSHLLR', url: '', name: 'OnePlus Nord Buds 4 Pro E518A', image_url: null, price: '4599.00', list_price: '9999.00', available: true, rating: '4.2', ratings_count: 3227, checked_at: '2026-12-24T16:14:44Z', failed_checks: 0, lowest: '4299.00', highest: '4999.00', pin: null, target: null, share: null };
const more = { at: '2026-12-24T10:00:00Z', returned: true,
  topics: [{ name: 'Sound quality', liked: 812, disliked: 96, about: 'Clear voices and strong bass.' }, { name: 'Value for money', liked: 410, disliked: 38, about: null }, { name: 'Connection', liked: 120, disliked: 101, about: long }, { name: 'Battery life', liked: 40, disliked: 188, about: 'Many say that it gets weaker after some months.' }],
  shops: [{ name: 'Clicktech Retail Private Ltd', price: '4599.00', rating: '4.4', ratings: 20331 }, { name: long, price: '4749.00', rating: null, ratings: null }], versions: [{ asin: 'B0GQTNXDYM', price: '4299.00' }] };
const details = { checked_at: product.checked_at, photos: [], features: ['Loud'], specs: [], stars: [1, 0, 0, 0, 3], bought: 6000, rank: null, seller: 'Clicktech', sellers: 2, delivery: [], options: [{ asin: 'B0GQTNXDYM', name: 'Radiant Gray' }, { asin: 'B0GQTSHLLR', name: 'Raven Black' }, { asin: 'B0GQTNXDYX', name: 'Blue' }], brand: null, path: [], more,
  good_price: { kind: 'usual', days: 40, days_needed: 14, usual: '4599.00', lowest: '4299.00', highest: '4999.00', list_price_seen: null, target: '4399.00', target_days: 6 } };
const purchase = { id: other, asin: 'B0GQTSHLLR', url: '', name: product.name, image_url: null, paid: '4399.00', bought_at: '2026-12-24T16:20:00Z', usual: '4599.00', lowest: '4299.00', highest: '4999.00', days: 40, price: '4199.00', available: true, checked_at: '2026-12-24T16:14:44Z', follow_until: '2099-01-03T10:00:00Z' };

async function member(page: Page, baseURL: string, { items = [product] as object[], found = details as object, bought = [] as object[], capacity = 60 } = {}) {
  const asked: [string, string, unknown][] = [], list = [...items], owned = [...bought];
  await page.route(secure + '/**', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, method = request.method(), reply = (json: unknown, code = 200) => route.fulfill({ status: code, json: json as object });
    if (!path.startsWith('/api/')) { const file = await fetch(baseURL + path + url.search); return route.fulfill({ status: file.status, contentType: file.headers.get('content-type') ?? undefined, body: Buffer.from(await file.arrayBuffer()) }); }
    if (path.endsWith('/csrf')) return reply({ csrf_token: 'proof' });
    if (path === '/api/auth/me') return reply({ id, email: 'someone@example.com', role: 'MEMBER', status: 'ACTIVE', created_at: '2026-10-19T10:00:00Z' });
    if (method !== 'GET') asked.push([method, path, request.postDataJSON()]);
    if (path.endsWith('/history')) return reply([{ checked_at: '2026-12-22T10:00:00Z', price: '4799.00', available: true }, { checked_at: '2026-12-23T10:00:00Z', price: '4599.00', available: true }]);
    if (path.endsWith('/details')) return reply(found);
    if (path.includes('/bought')) {
      if (method === 'GET') return reply(owned);
      if (method === 'POST') { list.length = 0; owned.push({ ...purchase, paid: request.postDataJSON().paid }); return reply(owned.at(-1), 201); }
      if (method === 'PATCH') { owned[0] = { ...owned[0], paid: request.postDataJSON().paid }; return reply(owned[0]); }
      owned.length = 0; return route.fulfill({ status: 204 });
    }
    if (method === 'PATCH') { Object.assign(list[0], request.postDataJSON()); return reply(list[0]); }
    if (method === 'POST' && path.endsWith('/products')) { list.push({ ...product, id: other, asin: 'itm0123456789abc', name: null, target: null }); return reply(list.at(-1), 201); }
    if (method === 'POST') return reply(list.at(-1));
    return reply({ items: list, capacity, telegram_linked: true });
  });
  return asked;
}
const fits = async (page: Page) => { await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0); };

test('what buyers write, what each shop and version costs, and a target to wait for', async ({ page, baseURL }) => {
  const asked = await member(page, baseURL!, { items: [{ ...product }] });
  await page.goto(`${secure}/#/products/${id}`);
  await expect(page.locator('.topics h3')).toHaveText(['They like', 'They disagree on', 'They don’t like']);
  await expect(page.getByText('812 of 908 like it')).toBeVisible();
  await expect(page.getByText('Buyers often return this one.')).toBeVisible();
  await expect(page.locator('.shops b')).toHaveText(['₹4,599', '₹4,749']);
  await expect(page.locator('.options li').filter({ hasText: 'Radiant Gray' }).locator('.option-price')).toHaveText('₹4,299');
  await expect(page.locator('.option-price')).toHaveCount(2); // The third has no known price, and nothing is made up for it.
  await page.getByRole('button', { name: 'Make ₹4,399 my target' }).click();
  await expect(page.getByText('Target saved: ₹4,399.')).toBeVisible();
  await expect(page.getByRole('button', { name: /my target/ })).toHaveCount(0);
  expect(asked).toEqual([['PATCH', '/api/tracker/products/' + id, { target: '4399' }]]);
  for (const width of [1440, 768, 390, 320]) { await page.setViewportSize({ width, height: 900 }); await fits(page); }
});
test('a product whose buyers wrote nothing has no empty part', async ({ page, baseURL }) => {
  await member(page, baseURL!, { found: { ...details, more: null } });
  await page.goto(`${secure}/#/products/${id}`);
  await expect(page.getByRole('heading', { name: 'Other versions' })).toBeVisible();
  await expect(page.locator('.topics, .shops, .option-price')).toHaveCount(0);
});
test('a bought product stands on a colour, with or without a clean picture', async ({ page, baseURL }) => {
  const picture = { contentType: 'image/svg+xml', headers: { 'access-control-allow-origin': '*' }, body: '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200"><rect width="300" height="200"/></svg>' };
  const image_url = 'https://m.media-amazon.com/images/I/51LRQwB1VhL._SL1500_.jpg', cutout = '/api/tracker/cutouts/0123456789abcdef012345.webp';
  await member(page, baseURL!, { bought: [{ ...purchase, image_url, cutout }, { ...purchase, id, image_url, usual: null }] });
  await page.route('https://m.media-amazon.com/**', route => route.fulfill(picture));
  await page.route(/\/api\/tracker\/cutouts\//, route => route.fulfill(picture));
  await page.goto(secure + '/#/bought');
  const places = page.locator('.bought-photo');
  await expect(places.nth(0)).toHaveAttribute('data-tone', 'buy');
  await expect(places.nth(0).locator('.photo')).toHaveClass(/photo-ready photo-free/);
  await expect(places.nth(1)).toHaveAttribute('data-tone', 'none');
  await expect(places.nth(1).locator('.photo')).toHaveClass(/photo-ready photo-paper/);
  for (const width of [1440, 390, 320]) { await page.setViewportSize({ width, height: 900 }); await fits(page); }
});
test('"I bought it" moves a product from the list to the bought ones', async ({ page, baseURL }) => {
  const asked = await member(page, baseURL!);
  await page.goto(`${secure}/#/products/${id}`);
  await page.getByRole('button', { name: 'I bought it' }).click();
  await expect(page.getByLabel('What did you pay?')).toHaveValue('4,599');
  await page.getByLabel('What did you pay?').fill('nothing');
  await page.getByRole('button', { name: 'I bought it' }).click();
  await expect(page.getByRole('alert')).toHaveText('Write what you paid as an amount, such as 4099.');
  await page.getByLabel('What did you pay?').fill('4,399');
  await page.getByRole('button', { name: 'I bought it' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('You saved ₹200.');
  await expect(page.getByText('₹200 less than its usual price')).toBeVisible();
  await expect(page.getByText('It costs ₹4,199 now, ₹200 less than you paid.')).toBeVisible();
  for (const width of [1440, 390, 320]) { await page.setViewportSize({ width, height: 900 }); await fits(page); }
  await page.getByRole('button', { name: 'Correct the price' }).click();
  await page.getByLabel('What did you pay?').fill('4299');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('You saved ₹300.');
  await page.getByRole('link', { name: 'Back to my products' }).click();
  await page.getByRole('link', { name: 'What you bought (1)' }).click();
  await page.getByRole('button', { name: /^Remove/ }).click();
  await page.getByRole('button', { name: 'Yes, remove it' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Nothing bought yet.');
  expect(asked.map(([method, , body]) => [method, body])).toEqual([['POST', { paid: '4399' }], ['PATCH', { paid: '4299' }], ['DELETE', {}]]);
});
test('a Flipkart link takes a PIN code too, and its page names the right shop', async ({ page, baseURL }) => {
  const asked = await member(page, baseURL!);
  await page.goto(secure + '/#/products');
  const link = 'https://www.flipkart.com/some-buds/p/itm0123456789abc?pid=X';
  await page.getByLabel('Amazon.in or Flipkart link').fill(link);
  await page.getByLabel('PIN code (optional)').fill('700001');
  await page.getByRole('button', { name: 'Watch it' }).click();
  await expect(page.getByRole('link', { name: 'Open on Flipkart' })).toHaveAttribute('href', 'https://www.flipkart.com/product/p/itm0123456789abc');
  await expect(page.getByLabel('PIN code')).toBeVisible();
  expect(asked[0]).toEqual(['POST', '/api/tracker/products', { product: link, target: null, pin: '700001' }]);
});
test('a link shared from another app waits in the box, ready for a price', async ({ page, baseURL }) => {
  await member(page, baseURL!);
  await page.goto(`${secure}/?title=Buds&text=${encodeURIComponent('See https://www.amazon.in/dp/B0GQTSHLLR')}`);
  await expect(page).toHaveURL(secure + '/#/products');
  await expect(page.getByLabel('Amazon.in or Flipkart link')).toHaveValue('https://www.amazon.in/dp/B0GQTSHLLR');
  await expect(page.getByLabel('Target price')).toBeFocused();
});
test('a link shared while the list is full is answered, and waits for a free place', async ({ page, baseURL }) => {
  await member(page, baseURL!, { capacity: 1 });
  await page.goto(`${secure}/?text=${encodeURIComponent('https://www.flipkart.com/product/p/itm0123456789abc')}`);
  await expect(page.getByRole('heading', { name: 'Your list is full.' })).toBeInViewport();
  await expect(page.getByText('So the product you shared wasn’t added.')).toBeInViewport();
  await page.goto(secure + '/#/settings'); await page.goto(secure + '/#/products');
  await expect(page.getByRole('heading', { level: 1 })).toBeInViewport();
});
test('deleting an account asks for the password and a word, and ends on the sign-in page', async ({ page, baseURL }) => {
  await member(page, baseURL!);
  const asked: unknown[] = [];
  await page.route(secure + '/api/auth/delete-account', route => { asked.push(route.request().postDataJSON()); return route.fulfill({ status: 204 }); });
  await page.goto(secure + '/#/settings');
  await page.getByText('Delete my account').first().click();
  const form = page.locator('details[open] form');
  await expect(form).toContainText('You can’t undo this.');
  await form.getByLabel('Current password').fill('a password of mine');
  await form.getByLabel('Type DELETE').fill('delete');
  await form.getByRole('button').click();
  await expect(form.getByRole('alert')).toHaveText('Type DELETE in capital letters to go on.');
  expect(asked).toEqual([]);
  await form.getByLabel('Current password').fill('a password of mine');
  await form.getByLabel('Type DELETE').fill('DELETE');
  await form.getByRole('button').click();
  await expect(page).toHaveURL(secure + '/#/login');
  await expect(page.getByText('Your account and everything in it are deleted.')).toBeVisible();
  expect(asked).toEqual([{ current_password: 'a password of mine', confirmation: 'DELETE' }]);
});
