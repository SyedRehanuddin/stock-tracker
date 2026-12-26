import { expect, test, type Page } from '@playwright/test';

const secure = 'https://localhost:5999';
const ids = ['11111111-2222-4333-8444-555555555551', '11111111-2222-4333-8444-555555555552', '11111111-2222-4333-8444-555555555553'];
const row = (n: number, more: object) => ({ id: ids[n], asin: ['B0GQTSHLLR', 'B0G2GMN6Y6', 'B0D4NLSP87'][n], url: '', name: ['OnePlus Nord Buds 4 Pro E518A', 'EvoFox Katana S Mini | Hot-Swappable', null][n], image_url: null, price: '4599.00', list_price: '4999.00', available: true, rating: '4.2', ratings_count: 3227, checked_at: new Date(Date.now() - 3_600_000).toISOString(), failed_checks: 0, lowest: '4599.00', highest: '4799.00', pin: null, target: '4099.00', ...more });
/** Account pages need https, so the page is served on a pretend secure address with a pretend server behind it. */
async function account(page: Page, baseURL: string, { signedIn = true, empty = false } = {}) {
  const state = { signedIn, choices: { lowest: false, big_drop: false, new_seller: false, weekly: false, quiet_from: null as number | null, quiet_until: null as number | null }, telegram: false, email: false, confirmed: false, pressed: true, single: false, items: empty ? [] : [row(0, {}), row(1, { price: '1599.00', target: '1599.00' }), row(2, { price: null, list_price: null, checked_at: null, available: null, lowest: null, highest: null, target: null, rating: null, ratings_count: null })], calls: [] as string[] };
  await page.route(secure + '/**', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, method = request.method();
    const reply = (body: unknown, status = 200) => status === 204 ? route.fulfill({ status }) : route.fulfill({ status, json: body as object });
    if (!path.startsWith('/api/')) {
      const file = await fetch(baseURL + path + url.search);
      return route.fulfill({ status: file.status, contentType: file.headers.get('content-type') ?? undefined, body: Buffer.from(await file.arrayBuffer()) });
    }
    if (path.endsWith('/csrf')) return reply({ csrf_token: 'proof' });
    if (method !== 'GET') { state.calls.push(`${method} ${path} ${request.postData()}`); expect(request.headers()['x-csrf-token']).toBe('proof'); }
    const me = { id: ids[0], email: 'someone@example.com', role: 'MEMBER', status: 'ACTIVE', created_at: '2026-10-19T10:00:00Z' };
    if (path.endsWith('/auth/register')) return reply(me, 201);
    if (path.endsWith('/login')) { state.signedIn = true; return reply(me); }
    if (path.endsWith('/logout')) { state.signedIn = false; return reply(null, 204); }
    if (path.includes('/auth/email/')) { if (request.postDataJSON().code === 'old') return reply({ detail: 'no' }, 400); state.confirmed = true; state.email = path.endsWith('confirm'); return reply(null, 204); }
    if (!state.signedIn) return reply({ detail: 'no' }, 401);
    if (path === '/api/auth/me') return reply(me);
    if (path === '/api/auth/sessions') return reply({ items: [{ id: ids[1], created_at: '2026-12-20T10:00:00Z', expires_at: '2027-01-20T10:00:00Z', revoked_at: null, current: true, status: 'ACTIVE' }], next_cursor: null });
    if (path === '/api/tracker/telegram/link') return reply({ url: 'https://t.me/example_bot?start=code', minutes: 15 });
    if (path === '/api/tracker/telegram/confirm') { state.telegram = state.pressed; return reply({ linked: state.pressed }); }
    if (path === '/api/tracker/email') { state.email = method === 'POST' && state.confirmed; return method === 'POST' ? reply({ on: state.email, asked: !state.email }) : reply(null, 204); }
    if (path === '/api/tracker/alerts') { if (method === 'PATCH') Object.assign(state.choices, request.postDataJSON()); return reply(state.choices); }
    const id = path.split('/')[4], item = state.items.find(entry => entry.id === id) as Record<string, unknown> | undefined;
    if (path.endsWith('/details')) return reply({ checked_at: null, photos: [], features: [], specs: [], stars: null, bought: null, rank: null, seller: null, sellers: null, delivery: [], options: [], brand: null, path: [], good_price: { kind: 'early', days: 2, days_needed: 14, usual: null, lowest: null, highest: null, list_price_seen: null } });
    if (path.endsWith('/history')) return reply(state.single ? [{ checked_at: '2026-12-23T10:00:00Z', price: '4599.00', available: true }] : [{ checked_at: '2026-12-22T10:00:00Z', price: '4799.00', available: true }, { checked_at: '2026-12-22T16:00:00Z', price: null, available: false }, { checked_at: '2026-12-23T10:00:00Z', price: '4599.00', available: true }]);
    if (path.endsWith('/check')) return reply({ detail: 'You can use "Check now" 5 times a day.' }, 429);
    if (method === 'PATCH') { Object.assign(item!, request.postDataJSON()); return reply(item); }
    if (method === 'DELETE') { state.items = state.items.filter(entry => entry.id !== id); return reply(null, 204); }
    if (method === 'POST') { const next = row(0, { target: request.postDataJSON().target }); state.items.push(next); return reply(next, 201); }
    return reply({ items: state.items, capacity: 5, telegram_linked: state.telegram, email_alerts: state.email, email_ready: true });
  });
  return state;
}

test('home: moving the target changes the answer', async ({ page }) => {
  await page.goto('/');
  const answer = page.locator('.hero .answer'), handle = page.getByRole('slider');
  await expect(answer).toHaveText('Not yet.');
  await handle.press('End');
  await expect(answer).toHaveText('Buy it.');
  await expect(page.locator('.hero')).toHaveAttribute('data-tone', 'buy');
  await handle.press('Home');
  await expect(answer).toHaveText('Not yet.');
  await expect(page.locator('.hero')).toHaveAttribute('data-tone', 'wait');
  await page.getByRole('button', { name: 'EvoFox Katana S Mini' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toContainText('EvoFox Katana S Mini');
});
test('home: each answer has its own movement, and none for people who turned motion off', async ({ page }) => {
  await page.goto('/');
  const photo = page.locator('.hero-photo'), handle = page.getByRole('slider');
  const moves = () => photo.locator('.photo').evaluate(element => getComputedStyle(element).animationName);
  await handle.press('Home');
  await expect(photo).toHaveAttribute('data-answer', 'wait'); expect(await moves()).toBe('no');
  await handle.press('End');
  await expect(photo).toHaveAttribute('data-answer', 'buy'); expect(await moves()).toBe('forward');
  for (let step = 0; step < 40 && await photo.getAttribute('data-answer') === 'buy'; step++) await handle.press('ArrowDown');
  await expect(photo).toHaveAttribute('data-answer', 'near'); expect(await moves()).toBe('reach');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.reload();
  await expect(page.locator('.stage-today')).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.getAnimations().filter(animation => animation.playState === 'running').length)).toBe(0);
});
test('a product\'s own page says its answer with a movement, in an account too', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!), moves = async (item: object) => {
    Object.assign(state.items[0], item);
    await page.goto('about:blank'); await page.goto(`${secure}/#/products/${ids[0]}`);
    return page.locator('.one-photo :is(.photo-paper, .photo-free .photo-holder)').evaluate(photo => getComputedStyle(photo).animationName);
  };
  expect(await moves({ price: '1000.00', target: '1000.00' })).toBe('forward');
  expect(await moves({ target: '990.00' })).toBe('reach');
  expect(await moves({ target: '500.00' })).toBe('no');
  expect(await moves({ target: null })).toBe('sink');
  expect(await moves({ target: '1000.00', available: false })).toBe('sink');
});
test('demo: open a product, change the target, undo, remove', async ({ page }) => {
  await page.goto('/#/demo');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Two to buy today.');
  await page.getByRole('link', { name: /Sony/ }).click();
  const amount = page.getByLabel('Buy at or below');
  await amount.fill('23,600'); await amount.press('Enter');
  await expect(page.locator('.one-answer')).toHaveText('Buy it.');
  await page.getByRole('button', { name: 'Undo' }).click();
  await expect(page.locator('.one-answer')).toHaveText('Almost.');
  await page.getByRole('button', { name: 'Stop watching this product' }).click();
  await page.getByRole('button', { name: 'Yes, stop' }).click();
  await expect(page.locator('.strip')).toHaveCount(4);
});
test('pages for members ask for sign-in', async ({ page, baseURL }) => {
  await account(page, baseURL!, { signedIn: false });
  await page.goto(secure + '/#/products');
  await expect(page.getByRole('heading', { name: 'Sign in', level: 1 })).toBeVisible();
  await page.getByLabel('Email').fill('someone@example.com');
  await page.getByLabel('Password').fill('a long private passphrase');
  await page.locator('form').getByRole('button', { name: 'Sign in' }).click();
  await expect(page.locator('.strip')).toHaveCount(3);
});
test('member: the list says how far each price is and can be sorted', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!);
  state.items[1] = row(1, { price: '1599.00', target: '1599.00', lowest: '1599.00', highest: '1999.00' });
  await page.goto(secure + '/#/products');
  const names = page.locator('.strip-name strong');
  await expect(names).toHaveText(['EvoFox Katana S Mini', 'OnePlus Nord Buds 4 Pro E518A', 'Amazon product B0D4NLSP87']);
  await expect(page.getByText('₹500 above your target. It has to drop 11%.')).toBeVisible();
  await expect(page.getByText('20% below its highest')).toBeVisible();
  // One of the three saved checks found it sold out, so the line has a gap.
  expect((await page.locator('.spark path').first().getAttribute('d'))!.match(/M/g)).toHaveLength(2);
  await page.getByRole('button', { name: 'Newest' }).click();
  await expect(names).toHaveText(['Amazon product B0D4NLSP87', 'EvoFox Katana S Mini', 'OnePlus Nord Buds 4 Pro E518A']);
  await page.reload();
  await expect(page.getByRole('button', { name: 'Newest' })).toHaveAttribute('aria-pressed', 'true');
  await expect(names.first()).toHaveText('Amazon product B0D4NLSP87');
  await page.getByRole('button', { name: 'Lowest price' }).click();
  await expect(names.first()).toHaveText('EvoFox Katana S Mini');
  expect(state.calls).toEqual([]);
});
test('member: list, target, check now and Telegram', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!);
  await page.goto(secure + '/#/products');
  await expect(page.locator('.strip .answer')).toHaveText(['Buy it.', 'Not yet.', 'Checking.']);
  if (process.env.SHOTS) await page.screenshot({ path: process.env.SHOTS + '/member-list.png', fullPage: true });
  await page.getByRole('link', { name: /OnePlus/ }).click();
  await page.getByRole('slider').press('ArrowRight');
  await expect(page.getByText('Target saved: ₹4,149.')).toBeVisible();
  expect(state.calls).toEqual([`PATCH /api/tracker/products/${ids[0]} {"target":"4149"}`]);
  await page.getByRole('button', { name: 'Check now' }).click();
  await expect(page.getByRole('alert')).toHaveText('You can use "Check now" 5 times a day.');
  if (process.env.SHOTS) await page.screenshot({ path: process.env.SHOTS + '/member-one.png', fullPage: true });
  await page.getByLabel('Main').getByRole('link', { name: 'Settings' }).click();
  await page.getByRole('button', { name: 'Connect Telegram' }).click();
  await expect(page.getByRole('link', { name: 'Open in the Telegram app' })).toHaveAttribute('href', 'https://t.me/example_bot?start=code');
  await page.getByRole('button', { name: 'Check now' }).click();
  await expect(page.getByText('Connected. Messages will arrive in Telegram.')).toBeVisible();
  if (process.env.SHOTS) await page.screenshot({ path: process.env.SHOTS + '/settings.png', fullPage: true });
  await page.getByRole('button', { name: 'Sign out', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Sign in', level: 1 })).toBeVisible();
});
test('member: signing out from any page takes two presses', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!), open = page.getByRole('button', { name: 'Your account' }), out = page.getByRole('button', { name: 'Sign out', exact: true });
  await page.goto(secure + '/#/products');
  await expect(page.locator('.strip').first()).toBeVisible();
  await expect(out).toHaveCount(0);
  await open.click();
  await expect(open).toHaveAttribute('aria-expanded', 'true');
  await expect(page.getByText('Signed in as someone@example.com')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(out).toHaveCount(0);
  await expect(open).toBeFocused();
  await open.click();
  await page.locator('h1').click();
  await expect(out).toHaveCount(0);
  expect(state.calls).toEqual([]);
  await open.press('Enter');
  await page.keyboard.press('Tab');
  await expect(out).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Sign in', level: 1 })).toBeVisible();
  await expect(page.getByText('You have signed out.')).toBeVisible();
  expect(state.calls).toHaveLength(1);
});
test('member: a small phone has Settings and Sign out in the account menu', async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 360, height: 700 });
  await account(page, baseURL!);
  await page.goto(secure + '/#/updates');
  await page.getByRole('button', { name: 'Your account' }).click();
  await page.getByLabel('Main').getByRole('link', { name: 'Settings' }).click();
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible();
  await page.getByRole('button', { name: 'Your account' }).click();
  await page.getByLabel('Main').getByRole('button', { name: 'Sign out', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Sign in', level: 1 })).toBeVisible();
});
test('member: a failed sign-out says so', async ({ page, baseURL }) => {
  await account(page, baseURL!);
  await page.route(/\/logout$/, route => route.fulfill({ status: 500, json: { detail: 'no' } }));
  // The home page and the demo look the same to a visitor, so they must not pass for a sign-out that worked.
  for (const hash of ['/#/products', '/#/home', '/#/demo']) {
    await page.goto('about:blank'); await page.goto(secure + hash);
    await page.getByRole('button', { name: 'Your account' }).click();
    await page.getByRole('button', { name: 'Sign out', exact: true }).click();
    await expect(page.getByText('this may or may not have worked')).toBeVisible();
    await page.getByRole('button', { name: 'Try again' }).click();
    await expect(page.locator('.strip').first()).toBeVisible();
  }
});
test('member: leaving the page still saves the target', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!);
  await page.goto(secure + '/#/products/' + ids[0]);
  await page.getByRole('slider').press('ArrowRight');
  await page.getByRole('link', { name: 'All products' }).click();
  await expect.poll(() => state.calls.length).toBe(1);
  await expect(page.getByText('Target ₹4,149')).toBeVisible();
});
test('member: the target can still be changed when the history does not load', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!);
  await page.route('**/history*', route => route.fulfill({ status: 500, json: {} }));
  await page.goto(secure + '/#/products/' + ids[0]);
  await page.getByRole('slider').press('ArrowRight');
  await expect.poll(() => state.calls.length).toBe(1);
});
test('member: a product without a price is checked straight away, once', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!);
  await page.goto(secure + '/#/products/' + ids[2]);
  await expect(page.getByText('5 times a day')).toBeVisible();
  await page.getByRole('link', { name: 'All products' }).click();
  await page.locator('a.strip', { hasText: 'B0D4NLSP87' }).click();
  await expect(page.getByRole('button', { name: 'Check now' })).toBeEnabled();
  expect(state.calls.filter(call => call.includes('/check'))).toHaveLength(1);
});
test('member: a new product loses its background by itself, without a reload', async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.install();
  const state = await account(page, baseURL!), picture = { contentType: 'image/svg+xml', headers: { 'access-control-allow-origin': '*' }, body: '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200"><rect width="300" height="200"/></svg>' };
  const item = state.items[2] as Record<string, unknown>, photo = page.locator('.one-photo .photo');
  let asked = 0;
  await page.route('https://m.media-amazon.com/**', route => route.fulfill(picture));
  await page.route(/\/api\/tracker\/cutouts\//, route => route.fulfill(picture));
  page.on('request', request => { if (request.url().endsWith('/api/tracker/products')) asked++; });
  item.image_url = 'https://m.media-amazon.com/images/I/51LRQwB1VhL._SL1500_.jpg';
  await page.goto(secure + '/#/products/' + ids[2]);
  await expect(photo).toHaveClass(/photo-ready photo-paper/);
  await page.evaluate(() => { (window as { same?: boolean }).same = true; });
  await expect(page.getByRole('button', { name: 'Check now' })).toBeEnabled();
  const place = () => page.getByRole('button', { name: 'Check now' }).boundingBox(), stood = await place();
  item.cutout = '/api/tracker/cutouts/0123456789abcdef012345.webp';
  // While the target handle is held nothing changes under the hand.
  await page.mouse.move(5, 300); await page.mouse.down();
  await page.clock.fastForward(21_000);
  await page.waitForTimeout(500);
  await expect(photo).toHaveClass(/photo-paper/);
  await page.mouse.up();
  await page.clock.fastForward(1000);
  await expect(photo).toHaveClass(/photo-ready photo-free/);
  expect(await page.evaluate(() => (window as { same?: boolean }).same)).toBe(true);
  expect(await place()).toEqual(stood);
  // Now that it is here, the page stops asking.
  const before = asked;
  for (let n = 0; n < 2; n++) { await page.clock.fastForward(21_000); await page.waitForTimeout(500); }
  expect(asked).toBe(before);
});
for (const address of ['/#/products', '/#/products/' + ids[0], '/#/settings']) test(`member: fits a small phone: ${address.replace(ids[0], 'one')}`, async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await account(page, baseURL!);
  await page.goto(secure + address);
  await page.getByRole('button', { name: 'Your account' }).click();
  await expect(page.getByLabel('Main').getByRole('link', { name: 'Settings' })).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
});
test('member: a product with one price already has the graph and a target to move', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!);
  state.single = true;
  await page.goto(secure + '/#/products/' + ids[0]);
  await expect(page.getByText('First price saved on 23 Dec.')).toBeVisible();
  const handle = page.getByRole('slider'), before = await handle.getAttribute('aria-valuetext');
  await expect(page.locator('.stage-goal')).toBeVisible();
  await handle.press('ArrowDown');
  await expect(handle).not.toHaveAttribute('aria-valuetext', before!);
  await expect(page.getByText(/^Target saved/)).toBeVisible();
});
test('member: messages of one product can be paused', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!); state.telegram = true;
  await page.goto(secure + '/#/products/' + ids[0]);
  await page.getByRole('button', { name: 'Pause messages' }).click();
  await expect(page.getByText('Messages about this product are paused.')).toBeVisible();
  expect(state.calls.at(-1)).toBe(`PATCH /api/tracker/products/${ids[0]} {"paused":true}`);
  await page.goto(secure + '/#/products');
  await expect(page.getByText('Messages are paused.')).toBeVisible();
  await page.goto(secure + '/#/products/' + ids[0]);
  await page.getByRole('button', { name: 'Start messages again' }).click();
  await expect(page.getByRole('button', { name: 'Pause messages' })).toBeVisible();
});
test('member: Telegram can be connected from a phone or by message', async ({ page, baseURL, context }) => {
  await page.clock.install();
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: secure });
  const state = await account(page, baseURL!);
  state.pressed = false;
  await page.goto(secure + '/#/settings');
  await page.getByRole('button', { name: 'Connect Telegram' }).click();
  await expect(page.getByRole('img', { name: 'QR code' })).toBeVisible();
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  await page.setViewportSize({ width: 1280, height: 800 });
  if (process.env.SHOTS) await page.screenshot({ path: process.env.SHOTS + '/telegram.png', fullPage: true });
  await expect(page.getByRole('link', { name: 'Open in Telegram Web' })).toHaveAttribute('href', 'https://web.telegram.org/k/#?tgaddr=tg%3A%2F%2Fresolve%3Fdomain%3Dexample_bot%26start%3Dcode');
  await page.getByText('Send the code yourself').click();
  await page.getByRole('button', { name: 'Copy' }).click();
  await expect(page.getByText('Copied.')).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('/start code');
  await page.getByRole('button', { name: 'Check now' }).click();
  await expect(page.getByText('Nothing has arrived yet.')).toBeVisible();
  await page.clock.fastForward('16:00');
  await expect(page.getByText('That code has expired.')).toBeVisible();
  await page.getByRole('button', { name: 'Make a new code' }).click();
  await expect(page.getByRole('img', { name: 'QR code' })).toBeVisible();
  state.pressed = true;
  await page.clock.fastForward(6000);
  await expect(page.getByText('Connected. Messages will arrive in Telegram.')).toBeVisible();
});
test('member: email alerts start only after the link in the email', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!);
  await page.goto(secure + '/#/products');
  await expect(page.getByRole('heading', { name: 'Where should we message you?' })).toBeVisible();
  await page.goto(secure + '/#/settings');
  await page.getByRole('button', { name: 'Turn on email alerts' }).click();
  await expect(page.getByText('Almost done. Open the link we sent to someone@example.com.')).toBeVisible();
  expect(state.email).toBe(false);
  await page.goto(secure + '/#/email/confirm/abc');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Price alerts by email?');
  expect(state.email).toBe(false); // Opening the page is not an answer.
  await page.getByRole('button', { name: 'Yes, email me' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Emails are on.');
  await page.getByRole('link', { name: 'Go to my products' }).click();
  await expect(page.locator('.strip')).toHaveCount(3);
  await expect(page.getByRole('heading', { name: 'Where should we message you?' })).toHaveCount(0);
  await page.goto(secure + '/#/settings');
  await page.getByRole('button', { name: 'Turn off' }).click();
  await expect(page.getByRole('button', { name: 'Turn on email alerts' })).toBeVisible();
  await page.getByRole('button', { name: 'Turn on email alerts' }).click();
  await expect(page.getByText('On. Price alerts also go to someone@example.com.')).toBeVisible();
});
test('member: more messages can be turned on, and quiet hours always fit', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!);
  await page.goto(secure + '/#/settings');
  await expect(page.getByText('Connect Telegram or turn on email first')).toBeVisible();
  const lowest = page.getByRole('checkbox', { name: /Lowest price so far/ }), from = page.locator('.quiet').getByLabel('From'), until = page.locator('.quiet').getByLabel('Until');
  await expect(lowest).not.toBeChecked();
  await lowest.check();
  await expect(page.getByText('Saved.')).toBeVisible();
  await expect(from).toHaveCount(0);
  await page.getByRole('checkbox', { name: /Quiet hours/ }).click();
  await expect(from).toHaveValue('22'); await expect(until).toHaveValue('7');
  await from.selectOption('7'); await expect(until).toHaveValue('8');
  await until.selectOption('7'); await expect(from).toHaveValue('6');
  await expect.poll(() => state.choices).toEqual({ lowest: true, big_drop: false, new_seller: false, weekly: false, quiet_from: 6, quiet_until: 7 });
  await page.getByRole('checkbox', { name: /Quiet hours/ }).click();
  await expect(from).toHaveCount(0);
  await page.reload();
  await expect(lowest).toBeChecked();
});
test('emails can be stopped from their link without signing in', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!, { signedIn: false });
  await page.goto(secure + '/#/email/stop/abc');
  await page.getByRole('button', { name: 'Stop the emails' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Emails are off.');
  expect(state.calls).toEqual(['POST /api/browser/auth/email/stop {"code":"abc"}']);
  await page.goto(secure + '/#/email/stop/old');
  await page.getByRole('button', { name: 'Stop the emails' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('This link no longer works.');
});
test('member: an empty list starts with adding a product', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!, { empty: true });
  await page.goto(secure + '/#/products');
  await page.getByLabel('Amazon.in or Flipkart link').fill('https://www.amazon.in/dp/B0GQTSHLLR');
  if (process.env.SHOTS) await page.screenshot({ path: process.env.SHOTS + '/member-empty.png', fullPage: true });
  await page.getByLabel('Target price').fill('4,099');
  await page.getByRole('button', { name: 'Watch it' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('OnePlus Nord Buds 4 Pro E518A');
  expect(state.calls[0]).toContain('"target":"4099","pin":null');
});
for (const address of ['/', '/#/demo', '/#/demo/headphones', '/#/login', '/#/register', '/#/forgot', '/#/reset/abc', '/#/email/confirm/abc'])
  test('fits a small phone: ' + address, async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 640 });
    await page.goto(address);
    await page.evaluate(() => document.fonts.ready);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
    const wide = await page.locator('.answer').evaluateAll(nodes => nodes.filter(node => { const range = document.createRange(); range.selectNodeContents(node); return range.getBoundingClientRect().right > 320; }).length);
    expect(wide).toBe(0);
  });
test('forgot password: ask for a link, then choose a new password', async ({ page, baseURL }) => {
  const shot = async (name: string) => { if (process.env.SHOTS) { await page.evaluate(() => document.fonts.ready); await page.waitForTimeout(700); await page.screenshot({ path: process.env.SHOTS + `/${name}.png` }); } };
  await account(page, baseURL!, { signedIn: false });
  const sent: string[] = [];
  let email = true, answer = 200, crowded = false;
  await page.route('**/api/browser/auth/password/*', route => {
    sent.push(route.request().postData()!);
    return route.request().url().endsWith('/forgot') ? route.fulfill({ status: 202, json: { email, telegram: true, minutes: 30, crowded } }) : answer === 200 ? route.fulfill({ json: { telegram_disconnected: true } }) : route.fulfill({ status: answer, json: { detail: 'no' } });
  });
  await page.goto(secure + '/#/login'); await shot('1-sign-in');
  await page.getByRole('link', { name: 'Forgot password?' }).click();
  await page.getByLabel('Your account’s email').fill('Someone@example.com'); await shot('2-forgot');
  await page.getByRole('button', { name: 'Send me a link' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Check your email.');
  await expect(page.getByText('Look in Spam')).toBeVisible(); await shot('3-sent');
  await expect(page.getByText('from your internet connection')).toHaveCount(0);
  email = false; crowded = true;
  await page.getByRole('button', { name: 'Send it again' }).click();
  await page.getByRole('button', { name: 'Send me a link' }).click();
  await expect(page.getByText('can’t be sent right now')).toBeVisible();
  await expect(page.getByText('Many links were asked for from your internet connection today.')).toBeVisible();
  expect(sent).toEqual(Array(2).fill('{"email":"someone@example.com"}'));

  await page.goto(secure + '/#/reset/one-time_code');
  const field = page.getByRole('textbox', { name: 'New password' }), save = page.getByRole('button', { name: 'Save new password' });
  await field.fill('short'); await save.click();
  await expect(page.getByRole('alert')).toContainText('10 to 128');
  expect(sent).toHaveLength(2);
  await field.fill('a long private passphrase'); await shot('4-new-password');
  await save.click();
  await expect(page.getByRole('heading', { name: 'Sign in', level: 1 })).toBeVisible();
  await expect(page.getByText('Sign in with your new password. Telegram was disconnected too. You can connect it again in Settings.')).toBeVisible(); await shot('5-done');
  expect(sent[2]).toBe('{"code":"one-time_code","new_password":"a long private passphrase"}');
  answer = 400;
  await page.goto(secure + '/#/reset/one-time_code');
  await field.fill('a long private passphrase'); await save.click();
  await expect(page.getByText('Each link works once')).toBeVisible(); await shot('6-ended');
  await page.getByRole('link', { name: 'Send me a new link' }).click();
  await expect(page.getByRole('heading', { name: 'Forgot your password?' })).toBeVisible();
});
test('member: the site offers their own products, not the demo', async ({ page, baseURL }) => {
  await account(page, baseURL!);
  await page.goto(secure + '/#/home');
  await expect(page.locator('.hero-offer .button')).toHaveText(['Open my products']);
  await expect(page.locator('.last .button')).toHaveText(['Open my products']);
  await expect(page.locator('.foot nav a')).toHaveText(['My products', 'Updates', 'Settings', 'Home page', 'Privacy and terms']);
  await expect(page.locator('a[href*="demo"]')).toHaveCount(0);
  await page.goto(secure + '/#/nowhere');
  await expect(page.locator('a[href*="demo"]')).toHaveCount(0);
  // The products are all of the same height, whatever the photo looks like.
  await page.goto(secure + '/#/products');
  await expect(page.locator('.strip-answer').first()).toBeVisible();
  const heights = await page.locator('.strip-answer').evaluateAll(all => all.map(item => Math.round(item.getBoundingClientRect().height)));
  expect(new Set(heights).size).toBe(1);
});
test('member: the site and its logo open their own products, and the home page stays in reach', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!);
  await page.goto(secure + '/');
  await expect(page).toHaveURL(/#\/products$/);
  await expect(page.locator('.strip').first()).toBeVisible();
  await page.getByRole('contentinfo').getByRole('link', { name: 'Home page' }).click();
  await expect(page.locator('.hero-pick')).toBeVisible();
  await page.getByRole('link', { name: 'BuyYet, my products' }).first().click();
  await expect(page.locator('.strip').first()).toBeVisible();
  // The demo and links from messages open what they name.
  await page.goto(secure + '/#/demo');
  await expect(page.locator('.strip')).toHaveCount(5);
  await page.goto(secure + '/#/products/' + ids[1]);
  await expect(page.getByRole('heading', { level: 1 })).toContainText('EvoFox');
  // After signing out, the same address is the home page again.
  state.signedIn = false;
  await page.evaluate(() => localStorage.removeItem('stocktracker.member'));
  await page.goto('about:blank'); await page.goto(secure + '/');
  await expect(page.locator('.hero-offer .button')).toHaveText(['Try the demo', 'Create account']);
  await expect(page).toHaveURL(secure + '/');
});
test('visitor: the footer leads to the privacy page and to the maker', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('.hero-offer .button')).toHaveText(['Try the demo', 'Create account']);
  await expect(page.locator('.foot-maker')).toContainText('Made by Syed Rehanuddin');
  await expect(page.locator('.foot-tip').getByRole('link', { name: 'buy me a coffee' })).toHaveAttribute('href', 'https://buymeacoffee.com/syedrehan');
  await page.locator('.foot').getByRole('link', { name: 'Privacy and terms' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Privacy and terms');
});
test('dark is the look for everyone, and a choice in Settings is kept', async ({ page }) => {
  const look = () => page.evaluate(() => document.documentElement.dataset.theme);
  await page.emulateMedia({ colorScheme: 'light' });
  await page.goto('/');
  expect(await look()).toBe('dark');
  for (const [saved, shown] of [['light', 'light'], ['system', 'light'], ['dark', 'dark']]) {
    await page.evaluate(value => localStorage.setItem('stocktracker.theme', value), saved);
    await page.reload();
    await expect(page.locator('h1')).toBeVisible();
    expect(await look()).toBe(shown);
  }
});
test('home: the graph keeps its own scale, and the old price is told beside it', async ({ page }) => {
  await page.goto('/');
  const graph = page.locator('.past svg');
  await expect(graph).toHaveAccessibleName(/Lowest ₹1,499, highest ₹1,799/);
  await expect(graph).not.toContainText('2,999');
  await expect(page.getByText('Its old price of ₹2,999 is far above this whole graph.')).toBeVisible();
});
test('home: a PIN code typed there appears in the message', async ({ page }) => {
  await page.goto('/');
  await page.getByLabel('Try a PIN code').fill('560001');
  await expect(page.locator('.message')).toContainText('Confirmed for PIN 560001');
});
test('phone: what to do next is on the first screen', async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 390, height: 664 });
  await page.goto('/');
  await expect(page.locator('.hero').getByText('watches Amazon.in and Flipkart')).toBeInViewport();
  await expect(page.locator('.hero').getByRole('link', { name: 'Try the demo' })).toBeInViewport({ ratio: 1 });
  await account(page, baseURL!);
  await page.goto(secure + '/#/products/' + ids[1]);
  await expect(page.getByRole('link', { name: 'Open on Amazon' }).first()).toBeInViewport({ ratio: 1 });
});
test('home: the same product at both shops, and the cheaper one marked', async ({ page }) => {
  await page.goto('/');
  const best = page.locator('.versus li[data-best]');
  await expect(best).toHaveCount(1);
  await expect(best).toContainText('Amazon'); await expect(best).toContainText('₹200 cheaper');
});
test('demo: the keyboard has one highest price', async ({ page }) => {
  await page.goto('/#/demo/keyboard');
  await expect(page.locator('.past').getByText('Flipkart ₹1,599 to ₹1,849')).toBeVisible();
  await expect(page.locator('.worth').getByText('₹1,799 highest')).toBeVisible();
});
test('member: the line ends at today’s dot, and the label stays off the line after a price drop', async ({ page, baseURL }) => {
  await account(page, baseURL!);
  const at = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString();
  await page.route('**/history', route => route.fulfill({ json: [[400, '5999.00'], [5, '5999.00'], [1, '4599.00']].map(([hours, price]) => ({ checked_at: at(Number(hours)), price, available: true })) }));
  await page.goto(secure + '/#/products/' + ids[1]);
  const drawn = (await page.locator('.stage-box > svg').boundingBox())!, dot = (await page.locator('.stage-dot').boundingBox())!, label = (await page.locator('.stage-today').boundingBox())!;
  expect(Math.abs(drawn.x + drawn.width - (dot.x + dot.width / 2))).toBeLessThan(1.5);
  // The old price is the highest one, so its line is the top of the drawing.
  const top = await page.locator('.stage-line').evaluate(line => line.getBoundingClientRect().top);
  expect(label.y + label.height < top || label.y > dot.y).toBe(true);
});
for (const [screen, size] of [['pc', { width: 1512, height: 777 }], ['phone', { width: 390, height: 844 }]] as const) for (const colorScheme of ['light', 'dark'] as const)
  test(`member: a price that is no longer checked says so, on a ${screen} in ${colorScheme}`, async ({ page, baseURL }) => {
    const shot = async (name: string) => { if (process.env.SHOTS) { await page.evaluate(() => document.fonts.ready); await page.waitForTimeout(1200); await page.screenshot({ path: process.env.SHOTS + `/${name}-${screen}-${colorScheme}.png`, fullPage: name === 'list' }); } };
    await page.setViewportSize(size); await page.addInitScript(value => localStorage.setItem('stocktracker.theme', value), colorScheme);
    const state = await account(page, baseURL!), old = new Date(Date.now() - 9 * 86_400_000).toISOString();
    // This one is under its target, but nobody has looked at the price for nine days.
    Object.assign(state.items[1], { stopped: true, checked_at: old }); Object.assign(state.items[2], { stopped: true });
    await page.goto(secure + '/#/products/' + ids[1]);
    await expect(page.locator('.one-answer')).toHaveText('Old price.');
    await expect(page.locator('.one-detail')).toContainText('This price is from');
    await expect(page.locator('.stage-today')).not.toContainText('today');
    await expect(page.locator('.one-status')).toContainText('Automatic checks have stopped.');
    await expect(page.locator('.nudge')).toContainText('Choose one, and the checks start again.');
    await expect(page.getByRole('button', { name: 'Check now' })).toBeEnabled(); await shot('product');
    await page.locator('.nudge').scrollIntoViewIfNeeded(); await shot('product-notice');
    await expect(page.locator('.messages')).toHaveCount(0); // It is asked once on a page.
    await page.goto(secure + '/#/products');
    await expect(page.locator('.strip')).toHaveCount(3);
    await expect(page.locator('h1')).toHaveText('Nothing to buy today.');
    await expect(page.locator('.strip', { hasText: 'EvoFox' })).toContainText('Checks have stopped.');
    await expect(page.locator('.nudge')).toContainText('Choose one, and the checks start again.'); await shot('list');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(size.width);
    await page.goto(secure + '/#/settings');
    await page.getByText('Sign out everywhere').first().click();
    await expect(page.getByText('and disconnects Telegram')).toBeVisible(); await shot('settings');
    state.pressed = true;
    await page.getByRole('button', { name: 'Connect Telegram' }).click();
    await page.getByRole('button', { name: 'Check now' }).click();
    await expect(page.getByText('Connected. Messages will arrive in Telegram.')).toBeVisible();
    await expect(page.getByText('until then products you added more than 7 days ago aren’t checked')).toBeVisible();
    await page.getByRole('link', { name: 'My products' }).first().click();
    await expect(page.locator('.strip')).toHaveCount(3);
    await expect(page.getByText('Checks have stopped.')).toHaveCount(0); // The next round checks them again.
  });
test('member: too many new accounts from one connection are explained without a countdown', async ({ page, baseURL }) => {
  await account(page, baseURL!, { signedIn: false });
  await page.route('**/api/browser/auth/register', route => route.fulfill({ status: 429, json: { detail: 'Many accounts were made from your internet connection today. Try again tomorrow, or use another connection, such as mobile data.' } }));
  await page.goto(secure + '/#/register');
  await page.getByRole('textbox', { name: /email/i }).fill('someone@example.com');
  await page.getByRole('textbox', { name: /password/i }).first().fill('a long private passphrase');
  await page.locator('form button.button').click();
  await expect(page.getByRole('alert')).toContainText('Try again tomorrow, or use another connection');
  await expect(page.getByText(/seconds/)).toHaveCount(0);
});
test('member: messages that cannot arrive are not promised', async ({ page, baseURL }) => {
  const state = await account(page, baseURL!);
  await page.goto(secure + '/#/products/' + ids[1]);
  await expect(page).toHaveTitle(/ \| BuyYet$/); await expect(page).not.toHaveTitle(/^Product \|/);
  await page.getByRole('button', { name: 'Your settings' }).click();
  await expect(page.getByRole('heading', { name: 'Your settings' })).toBeFocused();
  await expect(page.getByRole('heading', { name: 'Where should we message you?' })).toBeVisible();
  await expect(page.getByText('You get messages about this product.')).toHaveCount(0);
  state.telegram = true;
  await page.reload();
  await expect(page.getByText('You get messages about this product.')).toBeVisible();
});
test('member: Add a product at the top leads to the form', async ({ page, baseURL }) => {
  await account(page, baseURL!);
  await page.goto(secure + '/#/products');
  await page.getByRole('button', { name: 'Add a product' }).click();
  await expect(page.locator('.add input').first()).toBeFocused();
});
test('member: a sleeping server is asked again without a click', async ({ page, baseURL }) => {
  await page.clock.install();
  await account(page, baseURL!);
  let asleep = true;
  await page.route('**/api/auth/me', route => asleep ? route.fulfill({ status: 503, json: { detail: 'no' } }) : route.fallback());
  await page.goto(secure + '/#/products');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Waking up.');
  asleep = false;
  await page.clock.fastForward(9000);
  await expect(page.locator('.strip')).toHaveCount(3);
});
test('a first check that fails does not go on saying that it is checking', async ({ page, baseURL }) => {
  await account(page, baseURL!);
  await page.route('**/check', route => route.fulfill({ status: 502, json: { detail: 'The price couldn’t be read. Try again in a few minutes.' } }));
  await page.goto(secure + '/#/products/' + ids[2]);
  await expect(page.locator('.one-answer')).toHaveText('No price.');
  await expect(page.getByRole('alert')).toHaveText('The price couldn’t be read. Try again in a few minutes.');
  await page.getByRole('link', { name: 'All products' }).first().click();
  await expect(page.locator('.strip .answer')).toHaveText(['Buy it.', 'Not yet.', 'No price.']);
});
test('a link that can never work says so, and stays that way', async ({ page, baseURL }) => {
  await account(page, baseURL!);
  await page.route('**/check', route => route.fulfill({ status: 422, json: { detail: 'Amazon opens a different product for this link.' } }));
  await page.goto(secure + '/#/products/' + ids[2]);
  await expect(page.locator('.one-answer')).toHaveText('Wrong link.');
  await expect(page.getByRole('alert')).toHaveText('Amazon opens a different product for this link.');
  await page.getByRole('link', { name: 'All products' }).first().click();
  await expect(page.locator('.strip .answer')).toHaveText(['Buy it.', 'Not yet.', 'Wrong link.']);
  await page.locator('a.strip', { hasText: 'B0D4NLSP87' }).click();
  await expect(page.locator('.one-status')).toContainText('no longer checked by itself');
  await expect(page.getByRole('button', { name: 'Check now' })).toBeEnabled();
});
test('a slow first check says so, and the page waits for its answer', async ({ page, baseURL }) => {
  await page.clock.install();
  await account(page, baseURL!);
  let finish = () => {};
  const done = new Promise<void>(go => { finish = go; });
  await page.route('**/check', async route => { await done; await route.fulfill({ status: 502, json: { detail: 'It came after five minutes.' } }); });
  await page.goto(secure + '/#/products/' + ids[2]);
  await expect(page.locator('.one-status')).toHaveText('Getting its photo, name and price. This usually takes a few seconds.');
  await page.clock.fastForward(13_000);
  await expect(page.locator('.one-status')).toHaveText('Amazon needs longer than usual. This can take a minute.');
  await page.clock.fastForward(48_000);
  await expect(page.locator('.one-status')).toContainText('The shop is slow to answer.');
  await page.clock.fastForward(240_000);
  finish();
  await expect(page.getByRole('alert')).toHaveText('It came after five minutes.');
});
test('a page that breaks still leads on', async ({ page, baseURL }) => {
  await account(page, baseURL!);
  await page.goto(secure + '/#/products');
  await expect(page.locator('.strip')).toHaveCount(3);  // The list is there, so only the page itself can break.
  await page.goto(secure + '/#/settings');
  await expect(page.locator('h1')).toHaveText('Settings');
  await page.waitForLoadState('networkidle');
  await page.evaluate(() => { Intl.DateTimeFormat.prototype.format = () => { throw new Error('sample'); }; Object.defineProperty(Intl, 'DateTimeFormat', { value: () => { throw new Error('sample'); } }); location.hash = '#/products/11111111-2222-4333-8444-555555555551'; });
  await expect(page.locator('h1')).toHaveText('This page stopped.');
  await page.getByRole('link', { name: 'Go to the home page' }).click();
  await expect(page.locator('h1')).not.toHaveText('This page stopped.');
});
for (const [screen, size] of [['pc', { width: 1512, height: 777 }], ['phone', { width: 360, height: 740 }]] as const)
  test(`a stranger signs up, adds a product and is asked where to be messaged, on a ${screen}`, async ({ page, baseURL }) => {
    const shot = async (name: string) => { if (process.env.SHOTS) { await page.evaluate(() => document.fonts.ready); await page.waitForTimeout(1200); await page.screenshot({ path: process.env.SHOTS + `/stranger-${name}-${screen}.png`, fullPage: true }); } };
    await page.setViewportSize(size);
    const state = await account(page, baseURL!, { signedIn: false, empty: true });
    await page.goto(secure + '/'); await expect(page.locator('.hero-hint')).toHaveText(/^It costs ₹[\d,]+\. Your target is ₹[\d,]+\.$/);
    await expect(page.locator('.steps li')).toHaveCount(3);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(size.width); await shot('1-home');
    await page.locator('.top').getByRole('link', { name: screen === 'pc' ? 'Create account' : 'Sign up' }).click();
    await page.getByRole('textbox', { name: 'Email' }).fill('someone@example.com');
    await page.getByRole('textbox', { name: 'Password' }).fill('ten letters'); await shot('2-register');
    await page.locator('form button.button').click();
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('What do you want to buy?'); await shot('3-first');
    expect(state.calls.map(call => call.split(' ')[1].split('/').at(-1))).toEqual(['register', 'login']);
    await page.getByLabel('Amazon.in or Flipkart link').fill('https://www.amazon.in/dp/B0TESTAAA0'); await page.getByLabel('Target price').fill('4099');
    await page.getByRole('button', { name: 'Watch it' }).click();
    await expect(page.getByRole('heading', { name: 'Where should we message you?' })).toHaveCount(1); await shot('4-product');
    state.pressed = false;
    await page.locator('.nudge').getByRole('button', { name: 'Telegram' }).click();
    await expect(page.getByRole('img', { name: 'QR code' })).toBeVisible(); await shot('5-telegram');
    await page.locator('.nudge').getByRole('button', { name: 'Email' }).click();
    await expect(page.getByText('Almost done. Open the link we sent to someone@example.com.')).toBeVisible(); await shot('6-email');
    await page.locator('.nudge').getByRole('button', { name: 'Telegram' }).click();
    state.pressed = true;
    await page.locator('.nudge').getByRole('button', { name: 'Check now' }).click();
    await expect(page.getByRole('heading', { name: 'We can message you now.' })).toBeVisible(); await shot('7-connected');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(size.width);
  });
test('home: the hint beside the handle goes away after a drag with a finger', async ({ browser, baseURL }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }), page = await context.newPage();
  await page.goto(baseURL + '/'); const handle = page.getByRole('slider'), hint = page.getByText('Drag it up');
  await handle.scrollIntoViewIfNeeded(); await expect(hint).toBeVisible();
  const box = (await hint.boundingBox())!; expect(box.x + box.width).toBeLessThanOrEqual(390);
  const at = (await handle.boundingBox())!, touch = await context.newCDPSession(page), x = at.x + 60, y = at.y + at.height / 2, before = await page.evaluate(() => scrollY);
  await touch.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
  for (let step = 1; step <= 12; step++) await touch.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y: y - step * 15 }] });
  await touch.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  await expect(page.locator('.hero .answer')).toHaveText('Buy it.'); await expect(hint).toHaveCount(0); await expect(page.locator('.hero-near')).toContainText('your target');
  expect(await page.evaluate(() => scrollY)).toBe(before);
  await context.close();
});
test('the header stays on one line on a phone', async ({ page }) => {
  for (const width of [320, 360, 390, 430]) {
    await page.setViewportSize({ width, height: 800 });
    for (const hash of ['#/home', '#/demo', '#/demo/updates', '#/demo/keyboard', '#/login']) { await page.goto('/' + hash); await expect(page.locator('h1').first()).toBeVisible(); await expect.poll(async () => (await page.locator('.top').first().boundingBox())?.height ?? 999, { message: `${width} ${hash}` }).toBeLessThan(64); }
  }
});

test('a visit is counted once for each kind of page, and never for an account', async ({ page, baseURL, browser }) => {
  const told: unknown[] = [];
  const count = async (one: Page) => {
    await one.addInitScript(() => Object.defineProperty(navigator, 'webdriver', { get: () => false }));
    await one.route('**/api/tracker/visit', route => { told.push(route.request().postDataJSON()); return route.fulfill({ status: 204 }); });
  };
  await account(page, baseURL!, { signedIn: false }); await count(page);
  await page.goto(secure + '/'); await expect.poll(() => told).toEqual([{ page: 'home' }]);
  await page.goto(secure + '/#/demo'); await expect(page.locator('.strip').first()).toBeVisible();
  await page.goto(secure + '/#/register'); await expect(page.locator('h1')).toBeVisible();
  await page.goto(secure + '/#/'); await page.goto(secure + '/#/privacy');
  await expect(page.locator('h1')).toHaveText('Privacy and terms');
  expect(told).toEqual([{ page: 'home' }, { page: 'demo' }, { page: 'register' }]);
  const own = await (await browser.newContext({ ignoreHTTPSErrors: true })).newPage();
  await account(own, baseURL!); await count(own);
  await own.goto(secure + '/#/home'); await expect(own.locator('h1')).toBeVisible(); await own.waitForTimeout(500);
  expect(told).toHaveLength(3);
  await own.context().close();
});
