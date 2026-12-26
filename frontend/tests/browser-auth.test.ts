import { describe, expect, it } from 'vitest';
import { AuthError, createBrowserAuthClient, validateCredentials } from '../src/lib/browser-auth';

const account = { id: '06f64a44-2504-44f0-8dce-de052dcb1f43', email: 'member@example.com', role: 'MEMBER', status: 'ACTIVE', created_at: '2026-10-19T10:00:00Z' };
const credentials = { email: 'member@example.com', password: 'a long private passphrase' };
function fixture(responses: (Response | Error)[], origin = 'https://localhost:5173') {
  const seen: { path: string; init: RequestInit }[] = [];
  const transport: typeof fetch = async (path, init) => {
    seen.push({ path: String(path), init: init ?? {} });
    const next = responses.shift();
    if (next instanceof Error) throw next;
    if (!next) throw new Error('Unexpected request');
    return next;
  };
  return { client: createBrowserAuthClient({ transport, origin: () => origin }), seen };
}
const json = (data: unknown, status = 200, headers = {}) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json', ...headers } });
const csrf = () => json({ csrf_token: 'signed-non-bearer-csrf' });

describe('browser credential validation', () => {
  it('normalizes email while preserving spaces in a strong password', () => {
    expect(validateCredentials({ email: ' Member@Example.COM ', password: '  a private passphrase  ' }, true)).toEqual({ email: 'member@example.com', password: '  a private passphrase  ' });
  });
  it.each(['', 'a@', 'missing-at.example.com', 'a b@example.com', 'a..b@example.com', 'a@example', 'a@-example.com'])('rejects invalid email %s before transport', email => {
    expect(() => validateCredentials({ ...credentials, email }, true)).toThrow(AuthError);
  });
  it.each(['short', 'x'.repeat(9), ' '.repeat(15), 'x'.repeat(129), 'valid but\ncontrolled', '\ud800'.repeat(15)])('rejects invalid registration passwords without reflecting them', password => {
    try { validateCredentials({ ...credentials, password }, true); throw new Error('accepted'); }
    catch (error) { expect(error).toBeInstanceOf(AuthError); expect(String(error)).not.toContain(password); }
  });
  it('accepts the backend 15 and 128 code point boundaries and the bounded login contract', () => {
    expect(validateCredentials({ ...credentials, password: 'x'.repeat(10) }, true).password).toHaveLength(10);
    expect(validateCredentials({ ...credentials, password: '😀'.repeat(128) }, true).password).toBe('😀'.repeat(128));
    expect(validateCredentials({ ...credentials, password: 'x' }, false).password).toBe('x');
  });
});

describe('same-origin cookie transport', () => {
  it('bootstraps with the custom header, then logs in without returning a bearer', async () => {
    const { client, seen } = fixture([csrf(), json(account)]);
    expect(await client.login(credentials)).toEqual(account);
    expect(seen.map(call => call.path)).toEqual(['/api/browser/auth/csrf', '/api/browser/auth/login']);
    for (const { init } of seen) {
      expect(init).toMatchObject({ credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy: 'same-origin' });
      expect(new Headers(init.headers).has('Authorization')).toBe(false);
    }
    expect(new Headers(seen[0].init.headers).get('X-StockTracker-CSRF')).toBe('bootstrap');
    expect(new Headers(seen[1].init.headers).get('X-CSRF-Token')).toBe('signed-non-bearer-csrf');
    expect(JSON.parse(String(seen[1].init.body))).toEqual(credentials);
    expect(new Headers(seen[1].init.headers).get('Content-Type')).toBe('application/json');
  });
  it('creates an account without silently performing login', async () => {
    const { client, seen } = fixture([csrf(), json(account, 201)]);
    expect(await client.register(credentials)).toEqual(account);
    expect(seen.map(call => call.path)).toEqual(['/api/browser/auth/csrf', '/api/browser/auth/register']);
  });
  it('uses a new bootstrap for each deliberate mutation including logout', async () => {
    const { client, seen } = fixture([csrf(), json(account), json({ csrf_token: 'new-session-csrf' }), new Response(null, { status: 204 })]);
    await client.login(credentials);
    await client.logout();
    expect(seen.map(call => call.path)).toEqual(['/api/browser/auth/csrf', '/api/browser/auth/login', '/api/browser/auth/csrf', '/api/browser/auth/logout']);
    expect(new Headers(seen[3].init.headers).get('X-CSRF-Token')).toBe('new-session-csrf');
    expect(seen[3].init.body).toBe('{}');
  });
  it.each(['http://localhost:5173', 'http://127.0.0.1:5173', 'file:///private', ''])('blocks auth on %s before I/O', async origin => {
    const { client, seen } = fixture([], origin);
    await expect(client.login(credentials)).rejects.toMatchObject({ kind: 'https-required' });
    expect(seen).toHaveLength(0);
  });
  it.each(['/api/watchlist', '/api/settings', '/api/auth/me?secret=1', 'https://elsewhere.test/api/auth/me', '//elsewhere.test/api/auth/me'])('refuses non-allowlisted future owner requests: %s', async path => {
    const { client, seen } = fixture([]);
    await expect(client.request(path)).rejects.toMatchObject({ kind: 'blocked' });
    expect(seen).toHaveLength(0);
  });
  it('recognizes identity from a bounded validated response and discards unexpected bearer fields', async () => {
    const { client } = fixture([json({ ...account, access_token: 'must-not-be-held' })]);
    expect(await client.me()).toEqual(account);
  });
  it.each([json({ ...account, id: 'bad' }), json({ ...account, status: 'DISABLED' }), new Response('<html>fallback</html>', { headers: { 'Content-Type': 'text/html' } })])('fails closed on malformed identity responses', async response => {
    const { client } = fixture([response]);
    await expect(client.me()).rejects.toMatchObject({ kind: 'invalid-response' });
  });
  it('fails closed on malformed bootstrap without sending credentials', async () => {
    const { client, seen } = fixture([json({ csrf_token: '' })]);
    await expect(client.login(credentials)).rejects.toMatchObject({ kind: 'invalid-response' });
    expect(seen).toHaveLength(1);
  });
  it.each([
    [401, 'invalid-credentials'], [403, 'csrf'], [409, 'duplicate'], [422, 'validation'], [429, 'rate-limited'], [503, 'uncertain'],
  ])('maps status %s without exposing the server body', async (status, kind) => {
    const { client, seen } = fixture([csrf(), json({ detail: 'private-server-secret' }, Number(status), { 'Retry-After': '120' })]);
    const error = await client.login(credentials).catch((error: unknown) => error);
    expect(error).toMatchObject({ kind });
    expect(String(error)).not.toContain('private-server-secret');
    if (status === 429) expect(error).toMatchObject({ retryAfterSeconds: 120 });
    expect(seen).toHaveLength(2);
  });
  it('says when a new password is too common', async () => {
    const detail = 'Many people use this password, so it is easy to guess. Choose another one.';
    const { client } = fixture([csrf(), json({ detail }, 422)]);
    await expect(client.register({ ...credentials, password: 'Password@123' })).rejects.toMatchObject({ kind: 'validation', message: detail });
  });
  it('distinguishes an expired identity from invalid login credentials', async () => {
    const { client } = fixture([json({}, 401)]);
    await expect(client.me()).rejects.toMatchObject({ kind: 'session-expired' });
  });
  it('never retries a mutation whose outcome is uncertain', async () => {
    const { client, seen } = fixture([csrf(), new Error('network secret')]);
    await expect(client.login(credentials)).rejects.toMatchObject({ kind: 'uncertain' });
    expect(seen).toHaveLength(2);
  });
  it('does not send an already canceled operation', async () => {
    const controller = new AbortController(); controller.abort();
    const { client, seen } = fixture([]);
    await expect(client.me(controller.signal)).rejects.toMatchObject({ kind: 'canceled' });
    expect(seen).toHaveLength(0);
  });
});
