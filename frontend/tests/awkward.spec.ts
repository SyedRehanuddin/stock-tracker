import { deflateSync } from 'node:zlib';
import { expect, test, type Page } from '@playwright/test';

/**
 * Every page with products nobody planned for. Nothing may leave the screen, nothing may cover anything else, and all
 * words must be readable. Add new sections and new kinds of products here, not in a separate test.
 */
const secure = 'https://localhost:5999', photos = 'https://m.media-amazon.com/images/I/';
const uuid = (n: number) => `11111111-2222-4333-8444-${String(n).padStart(12, '0')}`;
type Colour = [number, number, number, number];
const WHITE: Colour = [255, 255, 255, 255], DARK: Colour = [40, 44, 52, 255];

function png(width: number, height: number, colour: (x: number, y: number) => Colour): Buffer {
  const raw = Buffer.alloc((width * 4 + 1) * height);
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) raw.set(colour(x, y), y * (width * 4 + 1) + 1 + x * 4);
  const crc = (data: Buffer) => { let value = ~0; for (const byte of data) { value ^= byte; for (let k = 0; k < 8; k++) value = value >>> 1 ^ (value & 1 ? 0xedb88320 : 0); } return ~value >>> 0; };
  const part = (name: string, data: Buffer) => { const body = Buffer.concat([Buffer.from(name), data]), size = Buffer.alloc(4), sum = Buffer.alloc(4); size.writeUInt32BE(data.length); sum.writeUInt32BE(crc(body)); return Buffer.concat([size, body, sum]); };
  const head = Buffer.alloc(13); head.writeUInt32BE(width, 0); head.writeUInt32BE(height, 4); head.set([8, 6, 0, 0, 0], 8);
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), part('IHDR', head), part('IDAT', deflateSync(raw)), part('IEND', Buffer.alloc(0))]);
}
const block = (width: number, height: number, w: number, h: number, inside: (x: number, y: number) => Colour = () => DARK, outside = WHITE) =>
  png(width, height, (x, y) => Math.abs(x - width / 2) < w / 2 && Math.abs(y - height / 2) < h / 2 ? inside(x, y) : outside);
const pictures: Record<string, Buffer | null> = {
  usual: block(300, 300, 200, 200), wide: block(600, 120, 580, 60), tall: block(120, 600, 60, 580), tiny: block(40, 40, 24, 24), coloured: block(300, 300, 150, 150, () => WHITE, [20, 90, 160, 255]),
  transparent: block(300, 300, 200, 200, () => DARK, [0, 0, 0, 0]), pale: block(300, 300, 220, 220, x => { const v = Math.round(250 - Math.abs(x - 150) / 4); return [v, v, v, 255]; }), missing: null,
};
/** The same photo without its background, as the server makes it. The last one is gone from the server. */
const cutouts: Record<string, Buffer | null> = { tall: block(60, 580, 60, 580, () => DARK, [0, 0, 0, 0]), pale: block(220, 220, 180, 220, () => [250, 250, 250, 255], [0, 0, 0, 0]), coloured: null };
const cutout = (image: string | null) => image && image in cutouts ? `/api/tracker/cutouts/${String(Object.keys(cutouts).indexOf(image)).padStart(22, '0')}.webp` : null;
interface Case { name: string | null; price: string | null; target: string | null; image: string | null; history: number; available?: boolean | null; list?: string; lowest?: string; highest?: string; checked?: boolean }
const cases: Case[] = [
  { name: 'Patriot Memory Viper Venom DDR5 RAM 32GB (2 x 16GB) 6000MHz CL30', price: '51599.00', target: '50999.00', image: 'wide', history: 1 },
  { name: 'Donaudampfschifffahrtselektrizitätenhauptbetriebswerkbauunterbeamtengesellschaft', price: '1299999.50', target: '1249999.50', image: 'tall', history: 400, list: '1899999.00', lowest: '1199999.00', highest: '1899999.00' },
  { name: 'X', price: '9.00', target: '5.00', image: 'tiny', history: 2 },
  { name: null, price: '799.00', target: null, image: null, history: 3 },
  { name: 'Professional Extra Large Stainless Steel Pressure Cooker and Everything Set, 12 Pieces', price: null, target: '4999.00', image: 'missing', history: 5, available: false },
  { name: 'White Wireless Earbuds', price: '2499.00', target: '999.00', image: 'pale', history: 40, lowest: '2499.00', highest: '24990.00' },
  { name: 'Phone', price: '100000.00', target: '99999.00', image: 'coloured', history: 3 },
  { name: 'Wall Clock', price: '450.00', target: '899999.00', image: 'transparent', history: 2 },
  { name: 'Desk Lamp', price: null, target: '700.00', image: 'usual', history: 0, available: null, checked: false },
  // This photo has a cut-out for the demo. In an account it must look like every other product.
  { name: 'Steel Water Bottle', price: '1000.00', target: '1000.00', image: '61wdrz1rzKL', history: 30, lowest: '100.00', highest: '1000.00' },
];
const now = Date.parse('2026-12-23T10:00:00Z');
/** The code in the address of a public page. */
const link = (n: number) => String(n).padStart(22, 'aB3');
const row = (item: Case, n: number) => ({ id: uuid(n), asin: 'B0TEST' + String(n).padStart(4, '0'), url: '', name: item.name, image_url: item.image && `${photos}${item.image}.png`, cutout: cutout(item.image), price: item.price, list_price: item.list ?? null, available: item.available === undefined ? true : item.available,
  rating: 4.3, ratings_count: 1234567, checked_at: item.checked === false ? null : new Date(now).toISOString(), failed_checks: n % 2, lowest: item.lowest ?? item.price, highest: item.highest ?? item.price, pin: null, target: item.target, share: n % 2 ? link(n) : null });
const past = (item: Case) => Array.from({ length: item.history }, (_, k) => ({ checked_at: new Date(now - (item.history - 1 - k) * 6 * 3600_000).toISOString(), price: item.price === null ? null : k === item.history - 1 ? item.price : Math.floor(k / Math.max(1, item.history / 20)) % 3 ? item.highest ?? item.price : item.lowest ?? item.price, available: item.price !== null }));

/** The longest, the emptiest and the usual reply for the lower part of the product page. */
const LONG = 'Donaudampfschifffahrtselektrizitätenhauptbetriebswerkbauunterbeamtengesellschaft';
function more(n: number, item: Case) {
  const price = Number(item.price ?? 0), money = (value: number) => value.toFixed(2);
  const good = { kind: 'none', days: 0, days_needed: 14, usual: null, lowest: null, highest: null, list_price_seen: null } as Record<string, unknown>;
  if (price) Object.assign(good, [{ kind: 'early', days: 1 }, { kind: 'lowest', days: 90, usual: money(price * 1.4), lowest: money(price), highest: money(price * 1.4), list_price_seen: false }, { kind: 'high', days: 30, usual: money(price / 2), lowest: money(price / 2), highest: money(price), list_price_seen: true }, { kind: 'usual', days: 14, usual: money(price), lowest: money(price), highest: money(price), list_price_seen: null }][n % 4]);
  const empty = { checked_at: null, photos: [], features: [], specs: [], stars: null, bought: null, rank: null, seller: null, sellers: null, delivery: [], options: [], brand: null, path: [], good_price: good };
  if (n % 3 === 0) return empty;
  const many = n % 3 === 1;
  return { ...empty, checked_at: '2026-12-23T16:14:44Z', photos: (many ? ['wide', 'tall', 'missing', 'usual', 'pale', 'coloured', 'tiny', 'transparent'] : ['usual']).map(name => `${photos}${name}.png`), features: many ? [LONG, 'Loud. '.repeat(60).trim()] : ['Small'],
    specs: many ? [...Array.from({ length: 30 }, (_, k) => [`Name ${k}`, `Value ${k}`]), [LONG, LONG]].reverse() : [['Colour', 'Black']], stars: many ? [999999, 0, 1, 20, 1234567] : [0, 0, 0, 0, 1], bought: many ? 100000 : null, rank: many ? { place: 1234567, name: LONG } : null, seller: many ? LONG : 'A', sellers: many ? 120 : 1,
    delivery: many ? ['FREE delivery ' + LONG, 'Or fastest delivery tomorrow'] : [], options: many ? [LONG, 'Red', 'A colour with quite a long name in ordinary words, 128 GB'].map((name, k) => ({ asin: `B00000000${k}`, name })) : [], brand: many ? LONG : null, path: many ? [LONG, 'Phones'] : [] };
}
const news = cases.flatMap((item, n) => { const base = { at: `2026-12-${String(23 - n).padStart(2, '0')}T10:00:00Z`, product_id: uuid(n + 1), name: item.name, before: null, after: null, seller_before: null, seller: null, text: null, status: null }; return [{ ...base, kind: 'price', before: '1299999.50', after: '9.00' }, { ...base, kind: 'seller', seller_before: LONG, seller: 'A' }, { ...base, kind: 'alert', product_id: null, text: LONG, status: 'not-sent' }]; });
async function serve(page: Page, baseURL: string, shown: Case[], linked = true) {
  const rows = shown.map(item => row(item, cases.indexOf(item) + 1));
  await page.route(photos + '**', route => { const name = /([a-z]+)\.png$/.exec(route.request().url())?.[1]; const picture = pictures[name ?? 'usual']; return picture ? route.fulfill({ body: picture, contentType: 'image/png', headers: { 'access-control-allow-origin': '*' } }) : route.fulfill({ status: 404 }); });
  await page.route(secure + '/**', async route => {
    const url = new URL(route.request().url()), path = url.pathname, reply = (json: unknown, status = 200) => route.fulfill({ status, json });
    if (!path.startsWith('/api/')) { const file = await fetch(baseURL + path + url.search); return route.fulfill({ status: file.status, contentType: file.headers.get('content-type') ?? undefined, body: Buffer.from(await file.arrayBuffer()) }); }
    if (path.startsWith('/api/tracker/shared/')) { const n = cases.findIndex((_, k) => path.endsWith(link(k + 1))) + 1; return n ? reply({ product: row(cases[n - 1], n), points: past(cases[n - 1]), details: { ...more(n, cases[n - 1]), delivery: [], options: [] } }) : reply({ detail: 'x' }, 404); }
    if (path.startsWith('/api/tracker/cutouts/')) { const body = Object.values(cutouts)[Number(path.slice(-6, -5))]; return body ? route.fulfill({ contentType: 'image/png', body }) : reply({}, 404); }
    if (path.endsWith('/csrf')) return reply({ csrf_token: 'x' });
    if (path === '/api/auth/me') return reply({ id: uuid(99), email: 'a.very.long.address.that.somebody.really.uses.every.day@mail.department.example.com', role: 'MEMBER', status: 'ACTIVE', created_at: '2026-10-19T10:00:00Z' });
    if (path === '/api/auth/sessions') return reply({ items: [1, 2].map(n => ({ id: uuid(n), created_at: '2026-12-20T10:00:00Z', expires_at: '2027-01-20T10:00:00Z', revoked_at: null, current: n === 1, status: 'ACTIVE' })), next_cursor: null });
    if (path.endsWith('/password/forgot')) return reply({ email: true, telegram: true, minutes: 30, crowded: true });
    if (path.endsWith('/telegram/link')) return reply({ url: 'https://t.me/A_Rather_Long_Name_For_A_Bot?start=AbCdEfGhIjKlMnOpQrStUvWxYz012345', minutes: 15 });
    if (path.endsWith('/telegram/confirm')) return reply({ linked: false });
    if (path.endsWith('/details')) { const n = Number(path.split('/')[4].slice(-12)); return reply(more(n, cases[n - 1])); }
    if (path === '/api/tracker/updates') return reply(rows.length ? news : []);
    if (path.endsWith('/history')) return reply(past(cases[Number(path.split('/')[4].slice(-12)) - 1]));
    if (path.endsWith('/check')) return reply({ detail: 'You can use "Check now" 5 times a day.' }, 429);
    if (path.startsWith('/api/tracker/products/')) return reply({ ...rows.find(entry => entry.id === path.split('/')[4])!, ...route.request().postDataJSON() });
    return reply({ items: rows, capacity: 5, telegram_linked: linked });
  });
}
/** What a person would call broken, as sentences. */
async function faults(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const wide = document.documentElement.clientWidth, found: string[] = [], boxes: { name: string; element: Element; l: number; r: number; t: number; b: number }[] = [];
    if (document.documentElement.scrollWidth > wide) found.push(`the page is ${document.documentElement.scrollWidth - wide}px too wide`);
    // The footer, or the scene on a page without one, is the last thing on the page and touches the bottom of the window.
    const last = document.querySelector('.foot, .door'), under = Math.max(innerHeight, document.documentElement.scrollHeight) - (last ? last.getBoundingClientRect().bottom + scrollY : 0);
    if (Math.abs(under) > 1) found.push(`there are ${Math.round(under)}px of nothing under the page`);
    const solid = '.stage-today, .stage-handle, .button, .ping, .choices button, input, .notice';
    const seen = (element: Element) => element.checkVisibility({ opacityProperty: true, visibilityProperty: true }) && !element.closest('.skip, .stage-read');
    const put = (name: string, element: Element, l: number, t: number, r: number, b: number) => { if (r - l > 1 && b - t > 1) boxes.push({ name, element, l, r, t: t + scrollY, b: b + scrollY }); };
    document.querySelectorAll(solid).forEach(element => { if (seen(element)) { const box = element.getBoundingClientRect(); put(element.className || element.tagName, element, box.left, box.top, box.right, box.bottom); } });
    document.querySelectorAll('.photo').forEach(element => {
      // The whole photo stands in its place, in its own shape. In a list it stands on the colour, or is a small card there while it still has its background.
      const place = element.getBoundingClientRect(), holder = element.querySelector('.photo-holder') as HTMLElement, inside = holder.firstElementChild as HTMLImageElement, box = holder.getBoundingClientRect(), size = `${Math.round(box.width)} by ${Math.round(box.height)}`;
      if (!seen(element)) return;
      if (Math.max(holder.offsetWidth, holder.offsetHeight) < 28) found.push(`a photo has only ${size}`);
      if (box.width > place.width + 1 || box.height > place.height + 1) found.push(`a photo of ${size} spills out of its place of ${Math.round(place.width)} by ${Math.round(place.height)}`);
      if (inside.naturalWidth && Math.abs(holder.offsetWidth - holder.offsetHeight * inside.naturalWidth / inside.naturalHeight) > 2 + inside.naturalWidth / inside.naturalHeight) found.push(`a photo of ${inside.naturalWidth} by ${inside.naturalHeight} is shown as ${size}`);
      const side = element.matches('.photo-paper');
      if ((side ? [holder, inside] : [element, holder, inside]).some(part => getComputedStyle(part).backgroundColor !== 'rgba(0, 0, 0, 0)' || getComputedStyle(part).borderWidth !== '0px' || getComputedStyle(part).padding !== '0px')) found.push('something was added around a photo');
      const colourful = element.closest('.strip-answer, .news-photo, .bought-photo')?.getBoundingClientRect();
      if (colourful && Math.min(place.top - colourful.top, colourful.bottom - place.bottom, place.left - colourful.left, colourful.right - place.right) < 7) found.push('a photo touches the end of its colour');
      put('photo', element, box.left, box.top, box.right, box.bottom);
    });
    const colour = (text: string) => { const values = (text.match(/[\d.]+/g) ?? []).map(Number); return values.length < 4 ? [...values, 1] : values; };
    const bright = (c: number[]) => c.slice(0, 3).map(v => v / 255).map(v => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const element = node.parentElement!, text = node.textContent!.trim();
      if (!text || !seen(element) || element.closest('script, style')) continue;
      const style = getComputedStyle(element), size = parseFloat(style.fontSize), range = document.createRange(); range.selectNodeContents(node);
      for (const line of range.getClientRects()) { const middle = (line.top + line.bottom) / 2; put(`"${text.slice(0, 40)}"`, element, line.left, middle - size * 0.36, line.right, middle + size * 0.36); }
      let back = [255, 255, 255]; const layers: number[][] = [];
      for (let at: Element | null = element; at; at = at.parentElement) { const c = colour(getComputedStyle(at).backgroundColor); if (c[3] > 0) layers.push(c); if (c[3] === 1) break; }
      for (const layer of layers.reverse()) back = back.map((v, i) => layer[i] * layer[3] + v * (1 - layer[3]));
      const [high, low] = [bright(colour(element.closest('svg') ? style.fill : style.color)), bright(back)].sort((a, b) => b - a), contrast = (high + 0.05) / (low + 0.05);
      if (contrast < (size >= 24 ? 3 : 4.5) && !element.closest(':disabled')) found.push(`${text.slice(0, 40)} is hard to read, contrast ${contrast.toFixed(1)}`);
    }
    for (const box of boxes) if (box.l < -1 || box.r > wide + 1) found.push(`${box.name} leaves the screen, ${Math.round(box.l)} to ${Math.round(box.r)} of ${wide}`);
    for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
      const a = boxes[i], b = boxes[j];
      if (a.element === b.element || a.element.contains(b.element) || b.element.contains(a.element) || a.element.closest('.ping') || b.element.closest('.ping') || a.element.closest('.secret') && b.element.closest('.secret') || !a.element.closest('.account-menu') !== !b.element.closest('.account-menu')) continue;
      const x = Math.min(a.r, b.r) - Math.max(a.l, b.l), y = Math.min(a.b, b.b) - Math.max(a.t, b.t);
      if (x > 2 && y > 2) found.push(`${a.name} covers ${b.name} by ${Math.round(x)} by ${Math.round(y)}`);
    }
    // The line along the bottom of an empty page stays clear of the words and buttons above it.
    document.querySelectorAll<SVGPathElement>('.plain-empty .ground path').forEach(path => {
      const matrix = path.getScreenCTM()!, points = Array.from({ length: 200 }, (_, k) => path.getPointAtLength(path.getTotalLength() * k / 199).matrixTransform(matrix));
      for (const box of boxes) if (box.element.closest('.news-none') && points.some(({ x, y }) => x > box.l && x < box.r && y + scrollY > box.t && y + scrollY < box.b)) found.push(`the line runs through ${box.name}`);
    });
    document.querySelectorAll('.headline, h2, .day strong').forEach(heading => heading.childNodes.forEach(node => {
      for (const word of node.nodeType === Node.TEXT_NODE ? node.textContent!.matchAll(/\S+/g) : []) {
        const range = document.createRange(); range.setStart(node, word.index); range.setEnd(node, word.index + word[0].length);
        if (new Set([...range.getClientRects()].map(box => Math.round(box.top))).size > 1) found.push(`the word ${word[0]} in a heading is split over two lines`);
      }
    }));
    document.querySelectorAll('.strip-answer').forEach(block => { const answer = block.querySelector('.answer')!.getBoundingClientRect(), box = block.getBoundingClientRect(); if (answer.right > box.right - 8) found.push(`${block.textContent} runs ${Math.round(answer.right - box.right + 8)}px too far in its colour`); });
    const picks = [...document.querySelectorAll('.hero-pick button')].map(button => Math.round(button.getBoundingClientRect().top));
    if (new Set(picks).size > 1) found.push('the small photos do not stand in one row');
    document.querySelectorAll('.amount input').forEach(input => { if (input.scrollWidth > input.clientWidth + 1) found.push('the target amount is cut off'); });
    return [...new Set(found)];
  });
}
const screens = [[320, 568], [390, 844], [768, 1024], [844, 390], [1024, 600], [1366, 768], [1903, 975], [3440, 1440]] as const;
async function look(page: Page, where: string, wrong: string[]) {
  await expect(page.locator('.photo-waiting')).toHaveCount(0);
  await expect(page.locator('.spark:not([data-ready=true])')).toHaveCount(0);
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(120);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/awk-${where.replace(/\W+/g, '-')}.png` });
  wrong.push(...(await faults(page)).map(fault => `${where}: ${fault}`));
}
async function everyPage(page: Page, baseURL: string, label: string) {
  const wrong: string[] = [];
  await serve(page, baseURL, cases);
  for (const [n, item] of cases.entries()) {
    await page.goto(secure + '/#/products/' + uuid(n + 1));
    await expect(page.locator('.one h1')).toBeVisible();
    await expect(page.locator('.stage-wait')).toHaveCount(0);
    await expect(page.locator('.worth-words')).toBeVisible();
    await page.evaluate(() => document.querySelectorAll('.full details').forEach(part => { (part as HTMLDetailsElement).open = true; }));
    // Only a missing photo gets a drawing.
    await expect(page.locator('.one-photo .photo')).toHaveClass((item.image ?? 'missing') === 'missing' ? /photo-failed/ : /photo-ready/);
    // Without its background where there is a cut-out that loads, and otherwise the whole photo on its card.
    await expect(page.locator('.one-photo .photo')).toHaveClass(item.image && cutouts[item.image] ? /photo-free/ : /photo-paper/);
    await look(page, `${label} product ${n + 1} ${item.name?.slice(0, 12) ?? 'no name'}`, wrong);
  }
  for (const [n, item] of cases.entries()) {
    await page.goto(`${secure}/p/${link(n + 1)}`);
    await expect(page.locator('.shared h1')).toBeVisible();
    await expect(page.locator('.one-photo .photo')).toHaveClass(item.image && cutouts[item.image] ? /photo-free/ : /photo-paper/);
    // Before the first price there is nothing to judge.
    await expect(page.locator('.worth-words')).toHaveCount(row(item, n + 1).checked_at === null ? 0 : 1);
    await page.evaluate(() => document.querySelectorAll('details').forEach(part => { part.open = true; }));
    await look(page, `${label} public ${n + 1} ${item.name?.slice(0, 12) ?? 'no name'}`, wrong);
  }
  await page.goto(`${secure}/p/${link(99)}`);
  await expect(page.locator('h1')).toHaveText('This link no longer works.');
  await look(page, `${label} public ended`, wrong);
  for (const [name, shown] of [['empty', []], ['first five', cases.slice(0, 5)], ['last five', cases.slice(5)]] as [string, Case[]][]) {
    await page.unrouteAll({ behavior: 'ignoreErrors' });
    await serve(page, baseURL, shown, false);
    await page.goto('about:blank'); await page.goto(secure + '/#/products');
    await expect(page.locator('.board h1, .door h1')).toBeVisible();
    await look(page, `${label} list ${name}`, wrong);
  }
  await page.goto(secure + '/#/settings');
  await page.getByRole('button', { name: 'Connect Telegram' }).click();
  await page.locator('details').evaluateAll(all => all.forEach(entry => { (entry as HTMLDetailsElement).open = true; }));
  await look(page, `${label} settings`, wrong);
  for (const hash of ['/#/home', '/#/demo', '/#/demo/keyboard', '/#/demo/updates', '/#/updates', '/#/login', '/', '/#/register', '/#/forgot', '/#/reset/AbCdEfGh', '/#/nowhere']) {
    if (hash.includes('login')) { await page.unrouteAll({ behavior: 'ignoreErrors' }); await serve(page, baseURL, []); await page.route('**/api/auth/me', route => route.fulfill({ status: 401, json: { detail: 'no' } })); }
    await page.goto('about:blank'); await page.goto(secure + hash);
    await expect(page.locator('h1')).toBeVisible();
    if (hash === '/' || hash === '/#/home') { await expect(page.locator('.last')).toBeVisible(); await expect(page.locator('.photo:not(.photo-ready)')).toHaveCount(0); }
    await look(page, `${label} ${hash}`, wrong);
    if (hash.includes('forgot')) {
      await page.getByLabel('Your account’s email').fill('a.very.long.address.that.somebody.really.uses.every.day@mail.department.example.com');
      await page.getByRole('button', { name: 'Send me a link' }).click();
      await expect(page.getByText('is on its way')).toBeVisible();
      await look(page, `${label} link sent`, wrong);
    }
  }
  expect(wrong).toEqual([]);
}
/** Little on the page: that is where a gap under the footer shows, and where nobody looks. */
async function shortPages(page: Page, baseURL: string, label: string) {
  const wrong: string[] = [], open = async (hash: string) => { await page.goto('about:blank'); await page.goto(secure + hash); await expect(page.locator('h1')).toBeVisible(); };
  const menu = async (where: string) => {
    await page.getByRole('button', { name: 'Your account' }).click();
    await expect(page.getByRole('button', { name: 'Sign out', exact: true }).first()).toBeInViewport({ ratio: 1 });
    await look(page, `${label} ${where} account menu`, wrong);
    await page.keyboard.press('Escape');
  };
  await serve(page, baseURL, cases.slice(0, 1));
  await page.route('**/api/tracker/updates', route => route.fulfill({ json: news.slice(0, 1) }));
  await page.route('**/api/tracker/bought', route => route.fulfill({ json: [] }));
  await open('/#/updates');
  await look(page, `${label} one change`, wrong);
  await menu('updates');
  await page.getByRole('button', { name: 'Messages' }).click();
  await expect(page.getByText('No messages yet.')).toBeVisible();
  await look(page, `${label} no messages`, wrong);
  await page.route('**/api/tracker/updates', route => route.fulfill({ json: news.slice(2, 3) }));
  await open('/#/updates');
  await page.getByRole('button', { name: 'Prices and stock' }).click();
  await expect(page.getByText('No price or stock changes yet.')).toBeVisible();
  await look(page, `${label} no prices`, wrong);
  await page.getByRole('button', { name: 'Show everything' }).click();
  await expect(page.locator('.news li')).toHaveCount(1);
  for (const hash of ['/#/products', '/#/products/' + uuid(1), '/#/bought', '/#/settings', '/#/privacy', '/#/home']) { await open(hash); await look(page, `${label} ${hash}`, wrong); await menu(hash); }
  await open(`/p/${link(1)}`); await menu('public page');
  await open('/#/demo');
  for (let left = await page.locator('.strip').count(); left > 0; left--) {
    await page.locator('.strip').first().click();
    await page.getByRole('button', { name: 'Stop watching this product' }).click();
    await page.getByRole('button', { name: 'Yes, stop' }).click();
    if (left > 1) await expect(page.locator('.strip')).toHaveCount(left - 1);
  }
  await expect(page.locator('h1')).toHaveText('Nothing left to watch.');
  await look(page, `${label} emptied demo`, wrong);
  await page.getByRole('button', { name: 'Reset the demo' }).click();
  await expect(page.locator('.strip').first()).toBeVisible();
  expect(wrong).toEqual([]);
}
test.use({ reducedMotion: 'reduce' } as never);
for (const [width, height] of [...screens, [1512, 777], [1920, 970], [1080, 1920]] as const) test(`a short page ends at the bottom of a ${width} by ${height} screen`, async ({ page, baseURL }) => {
  test.setTimeout(120_000);
  await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: width % 4 ? 'dark' : 'light' });
  await page.setViewportSize({ width, height });
  await shortPages(page, baseURL!, `short ${width}`);
});
for (const [width, height] of screens) test(`any product fits a ${width} by ${height} screen`, async ({ page, baseURL }) => {
  test.setTimeout(120_000);
  await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: width % 4 ? 'dark' : 'light' });
  await page.setViewportSize({ width, height });
  await everyPage(page, baseURL!, `${width}`);
});
for (const [width, height] of [[390, 844], [1366, 768]] as const) test(`large text fits a ${width} by ${height} screen`, async ({ page, baseURL }) => {
  test.setTimeout(120_000);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.setViewportSize({ width, height });
  await (await page.context().newCDPSession(page)).send('Page.setFontSizes', { fontSizes: { standard: 24, fixed: 20 } });
  await everyPage(page, baseURL!, `large ${width}`);
});

for (const [width, height] of [[390, 844], [1512, 777]] as const) test(`a photo stays on its place while it moves, ${width} by ${height}`, async ({ page, baseURL }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width, height });
  await page.emulateMedia({ reducedMotion: 'no-preference', colorScheme: 'dark' });
  await serve(page, baseURL!, cases);
  const settle = () => page.evaluate(() => document.getAnimations().forEach(move => { try { move.finish(); } catch { move.cancel(); } }));
  const hold = (at: number) => page.evaluate(time => { const moves = document.getAnimations(); moves.forEach(move => { move.pause(); move.currentTime = time; }); return moves.length; }, at);
  await page.goto(secure + '/#/products');
  await expect(page.locator('.strip')).toHaveCount(cases.length);
  // Directly on the colour where there is a cut-out, and otherwise the whole photo on a small card.
  await expect(page.locator('.strip-answer .photo-free')).toHaveCount(cases.filter(item => item.image && cutouts[item.image]).length);
  for (const strip of await page.locator('.strip').all()) {
    await strip.scrollIntoViewIfNeeded(); await page.mouse.move(1, 1);
    await expect(strip.locator('.photo-waiting')).toHaveCount(0);
    await page.waitForTimeout(500); await settle();
    // The words on the colour must be the same picture before and during the movement.
    const card = (await strip.locator('.strip-answer').boundingBox())!, side = (await strip.locator('.photo').boundingBox())!, left = side.x < card.x + card.width / 2;
    // Without the round corners at its end, where the row behind the card changes its colour.
    const clip = left ? { x: side.x + side.width + 14, y: card.y + 1, width: card.x + card.width - side.x - side.width - 30, height: card.height - 2 } : { x: card.x + 16, y: card.y + 1, width: side.x - card.x - 24, height: card.height - 2 };
    const before = await page.screenshot({ clip });
    await strip.hover();
    expect(await hold(190)).toBeGreaterThan(0);
    expect((await page.screenshot({ clip })).equals(before), await strip.innerText()).toBe(true);
    await settle();
  }
  // On the page of one product the place moves with its photo, never the photo alone.
  await page.goto(secure + '/#/products/' + uuid(10));
  await expect(page.locator('.one-photo .photo-ready')).toBeVisible();
  for (const target of ['1100', '960', '400']) {
    await page.locator('.amount-box input').fill(target); await page.locator('.amount-box input').press('Enter');
    await expect.poll(() => page.evaluate(() => document.getAnimations().map(move => (move.effect as KeyframeEffect).target).filter(part => part?.closest('.one-photo')).map(part => part!.classList.contains('photo-holder') || part!.tagName === 'IMG' ? 'inside' : 'place'))).toContain('place');
    expect(await page.evaluate(() => document.getAnimations().some(move => (move.effect as KeyframeEffect).target?.matches('.one-photo .photo-holder')))).toBe(false);
    await page.waitForTimeout(1000);
  }
});
/** Starts the movement of the photo again and stops it where the photo is largest. */
const largest = (page: Page) => page.evaluate(() => {
  const photo = [...document.querySelectorAll<HTMLElement>('.hero-photo .photo, .one-photo :is(.photo-paper, .photo-free .photo-holder)')].find(one => getComputedStyle(one).animationName === 'forward');
  if (!photo) return false;
  photo.style.animation = 'none'; photo.getBoundingClientRect(); photo.style.animation = '';
  for (const one of document.getAnimations()) if ((one as CSSAnimation).animationName === 'forward') { one.pause(); one.currentTime = Number(one.effect!.getTiming().delay) + 306; } else if (one.effect!.getComputedTiming().endTime !== Infinity) one.finish();
  return true;
});
for (const [width, height] of [[1512, 777], [1920, 970], [1024, 600], [768, 1024], [390, 844], [320, 568], [844, 390]]) test(`a good price comes forward without covering anything on a ${width} by ${height} screen`, async ({ page, baseURL }) => {
  await page.setViewportSize({ width, height });
  const wrong: Record<string, string[]> = {}, look = async (name: string) => {
    await expect(page.locator('.photo-waiting')).toHaveCount(0);
    await expect.poll(() => largest(page)).toBe(true);
    const found = (await faults(page)).filter(fault => /photo/.test(fault) && !fault.includes('spills out of its place'));
    // The dark bar at the top would cut it off.
    const under = await page.evaluate(() => document.querySelector('.top')!.getBoundingClientRect().bottom - document.querySelector(':is(.hero-photo, .one-photo) .photo-holder')!.getBoundingClientRect().top);
    if (under > 0) found.push(`${Math.round(under)}px of the photo are under the top bar`);
    if (found.length) wrong[name] = found;
  };
  await page.goto('/');
  for (const pick of await page.locator('.hero-pick button').all()) { await pick.click(); await page.getByRole('slider').press('End'); await look('home ' + await pick.getAttribute('aria-label')); }
  await serve(page, baseURL!, cases);
  await page.route(secure + '/api/tracker/products', route => route.fulfill({ json: { items: cases.map((item, n) => ({ ...row(item, n + 1), target: item.price })), capacity: 10, telegram_linked: true } }));
  for (const [n, item] of cases.entries()) if (item.price) { await page.goto('about:blank'); await page.goto(`${secure}/#/products/${uuid(n + 1)}`); await look(String(item.name)); }
  expect(wrong).toEqual({});
});
