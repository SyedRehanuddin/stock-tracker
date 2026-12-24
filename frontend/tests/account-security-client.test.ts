import { describe, expect, it, vi } from 'vitest';
import { createBrowserAuthClient } from '../src/lib/browser-auth';
import { createAuthSession } from '../src/lib/auth-session';

const id = '06f64a44-2504-44f0-8dce-de052dcb1f43';
const other = '16f64a44-2504-44f0-8dce-de052dcb1f43';
const account = { id, email: 'member@example.com', role: 'MEMBER', status: 'ACTIVE', created_at: '2026-10-19T10:00:00Z' };
const json = (value: unknown, status = 200, headers = {}) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json', ...headers } });
const csrf = () => json({ csrf_token: 'fresh-proof' });
const noContent = () => new Response(null, { status: 204 });
function streamedNoContent(stream: ReadableStream<Uint8Array>) {
  const response = noContent();
  // Chromium exposes a stream for a real HTTP204, unlike Node's constructor.
  Object.defineProperty(response, 'body', { value: stream });
  return response;
}
function fixture(responses: (Response | Promise<Response> | Error)[]) {
  const seen: { path: string; init: RequestInit }[] = [];
  const client = createBrowserAuthClient({ origin: () => 'https://localhost:5173', transport: async (path, init) => {
    seen.push({ path: String(path), init: init ?? {} });
    const next = responses.shift();
    if (next instanceof Error) throw next;
    if (!next) throw Error('Unexpected request');
    return next;
  } });
  return { client, seen, session: createAuthSession(client) };
}

describe('account security transport', () => {
  it('accepts a browser204 with an observable zero-byte stream', async () => {
    const response = streamedNoContent(new ReadableStream<Uint8Array>({ start(controller) { controller.close(); } }));
    const { client, seen } = fixture([csrf(), json(account), response]);
    await expect(client.securityAction({ kind: 'logout-all', current_password: 'private' }, id)).resolves.toEqual({ signedOut: true });
    expect(seen.filter(call => call.init.method === 'POST')).toHaveLength(1);
  });
  it('rejects a nonempty observable204 stream and never retries the write', async () => {
    const response = streamedNoContent(new ReadableStream<Uint8Array>({ start(controller) { controller.enqueue(new TextEncoder().encode('{}')); controller.close(); } }));
    const { client, seen } = fixture([csrf(), json(account), response]);
    await expect(client.securityAction({ kind: 'logout-all', current_password: 'private' }, id)).rejects.toMatchObject({ kind: 'invalid-response' });
    expect(seen.filter(call => call.init.method === 'POST')).toHaveLength(1);
  });
  it('keeps the request deadline while waiting for an observable204 body to end', async () => {
    const deadline = new AbortController();
    const timeout = vi.spyOn(AbortSignal, 'timeout').mockReturnValue(deadline.signal);
    let canceled = false;
    const response = streamedNoContent(new ReadableStream<Uint8Array>({ cancel() { canceled = true; } }));
    const { client } = fixture([csrf(), json(account), response]);
    try {
      const action = client.securityAction({ kind: 'logout-all', current_password: 'private' }, id);
      const outcome = action.then(value => ({ value }), error => ({ error }));
      await new Promise(done => setTimeout(done, 0));
      deadline.abort();
      expect(await outcome).toMatchObject({ error: { kind: 'uncertain' } });
      expect(canceled).toBe(true);
    } finally { timeout.mockRestore(); }
  });
  it('does not read sessions for a silently changed cookie owner', async () => {
    const { client, seen } = fixture([json({ ...account, id: other })]);
    await expect(client.accountSecurity.sessions(id)).rejects.toMatchObject({ kind: 'csrf' });
    expect(seen.map(call => call.path)).toEqual(['/api/auth/me']);
  });
  it('discards a session page if the cookie owner changed during the page request', async () => {
    const { client, seen } = fixture([json(account), json({ items: [], next_cursor: null }), json({ ...account, id: other })]);
    await expect(client.accountSecurity.sessions(id)).rejects.toMatchObject({ kind: 'csrf' });
    expect(seen.map(call => call.path)).toEqual(['/api/auth/me', '/api/auth/sessions?limit=20', '/api/auth/me']);
  });
  it('never returns a page when aborted during its final identity check', async () => {
    let resolve!: (value: Response) => void;
    const pending = new Promise<Response>(done => { resolve = done; });
    const { client } = fixture([json(account), json({ items: [], next_cursor: null }), pending]);
    const controller = new AbortController();
    const page = client.accountSecurity.sessions(id, null, controller.signal);
    await new Promise(done => setTimeout(done, 0));
    controller.abort();
    resolve(json(account));
    await expect(page).rejects.toMatchObject({ kind: 'canceled' });
  });
  it('refuses every account mutation when the cookie owner changed before the fresh identity check', async () => {
    const actions = [
      { kind: 'logout-all' as const, current_password: 'shared password' },
      { kind: 'change-password' as const, current_password: 'shared password', new_password: 'new private password' },
      { kind: 'delete-account' as const, current_password: 'shared password', confirmation: 'DELETE' as const },
      { kind: 'revoke' as const, sessionId: id, current: true },
    ];
    for (const action of actions) {
      const { client, seen } = fixture([csrf(), json({ ...account, id: other })]);
      await expect(client.securityAction(action, id)).rejects.toMatchObject({ kind: 'csrf' });
      expect(seen.map(call => [call.path, call.init.method])).toEqual([['/api/browser/auth/csrf', 'GET'], ['/api/auth/me', 'GET']]);
    }
  });
  it('exposes only bounded owned session fields and a fixed cursor request', async () => {
    const row = { id, created_at: '2026-10-19T10:00:00Z', expires_at: '2026-11-19T10:00:00Z', revoked_at: null, current: true, status: 'ACTIVE' };
    const { client, seen } = fixture([json(account), json({ items: [{ ...row, access_token: 'must-not-enter-state', device: 'invented' }], next_cursor: null }), json(account)]);
    expect(client.accountSecurity).toBeDefined();
    expect(await client.accountSecurity.sessions(id, other)).toEqual({ items: [row], next_cursor: null });
    expect(seen[1].path).toBe('/api/auth/sessions?limit=20&cursor=' + other);
  });
  it('bootstraps every mutation and sends only the supported path, method and body', async () => {
    const { client, seen } = fixture([csrf(), json(account), noContent(), json(account), csrf(), json(account), noContent()]);
    await client.securityAction({ kind: 'revoke', sessionId: other, current: false }, id);
    await client.securityAction({ kind: 'logout-all', current_password: '  private password  ' }, id);
    expect(seen.map(call => [call.path, call.init.method])).toEqual([
      ['/api/browser/auth/csrf', 'GET'], ['/api/auth/me', 'GET'], ['/api/auth/sessions/' + other, 'DELETE'], ['/api/auth/me', 'GET'],
      ['/api/browser/auth/csrf', 'GET'], ['/api/auth/me', 'GET'], ['/api/auth/logout-all', 'POST'],
    ]);
    expect(seen[2].init.body).toBe('{}');
    expect(JSON.parse(String(seen[6].init.body))).toEqual({ current_password: '  private password  ' });
    expect(new Headers(seen[6].init.headers).get('X-CSRF-Token')).toBe('fresh-proof');
  });
  it.each([
    [json({ detail: 'Current password is incorrect.' }, 403), 'reauthentication'],
    [json({ detail: 'Browser request rejected.' }, 403), 'csrf'],
    [json({ detail: 'Current password is incorrect.', token: 'hidden' }, 403), 'csrf'],
    [json({}, 409), 'conflict'], [json({}, 404), 'not-found'], [json({}, 422), 'validation'],
    [json({}, 429, { 'Retry-After': '30' }), 'rate-limited'], [json({}, 200), 'invalid-response'],
    [new Error('private network error'), 'uncertain'],
  ])('classifies an account action failure without exposing server bodies (%s)', async (response, kind) => {
    const { client, seen } = fixture([csrf(), json(account), response]);
    await expect(client.securityAction({ kind: 'logout-all', current_password: 'private' }, id)).rejects.toMatchObject({ kind });
    expect(seen).toHaveLength(3);
  });
  it('rejects invalid fields before touching the transport', async () => {
    const { client, seen } = fixture([]);
    await expect(client.securityAction({ kind: 'change-password', current_password: 'old', new_password: 'short' }, id)).rejects.toMatchObject({ kind: 'validation' });
    await expect(client.accountSecurity.sessions(id, 'bad?owner=other')).rejects.toMatchObject({ kind: 'validation' });
    expect(seen).toEqual([]);
  });
  it.each([
    json({ items: [], next_cursor: null, padding: 'x'.repeat(33000) }),
    json({ items: [], next_cursor: null }, 200, { 'Content-Length': '40000' }),
    json({ items: [], next_cursor: null }, 200, { 'Content-Length': 'invalid' }),
    new Response('{not-json', { headers: { 'Content-Type': 'application/json' } }),
  ])('rejects oversized or malformed session pages without returning partial data', async response => {
    const { client } = fixture([json(account), response]);
    await expect(client.accountSecurity.sessions(id)).rejects.toMatchObject({ kind: 'invalid-response' });
  });
  it('does not treat an oversized wrong-password response as confirmed reauthentication failure', async () => {
    const response = new Response(' '.repeat(300) + '{"detail":"Current password is incorrect."}', { status: 403, headers: { 'Content-Type': 'application/json' } });
    const { client } = fixture([csrf(), json(account), response]);
    await expect(client.securityAction({ kind: 'logout-all', current_password: 'private' }, id)).rejects.toMatchObject({ kind: 'csrf' });
  });
  it('sends the exact password-change and deactivation inputs without retaining action metadata', async () => {
    const { client, seen } = fixture([csrf(), json(account), noContent(), csrf(), json(account), noContent()]);
    await client.securityAction({ kind: 'change-password', current_password: 'old', new_password: '  new long password  ' }, id);
    await client.securityAction({ kind: 'delete-account', current_password: 'private', confirmation: 'DELETE' }, id);
    expect(seen[2].path).toBe('/api/auth/change-password');
    expect(JSON.parse(String(seen[2].init.body))).toEqual({ current_password: 'old', new_password: '  new long password  ' });
    expect(seen[5].path).toBe('/api/auth/delete-account');
    expect(JSON.parse(String(seen[5].init.body))).toEqual({ current_password: 'private', confirmation: 'DELETE' });
  });
});

describe('account security session state', () => {
  it('clears stale owner state when the bound session reader detects a cookie switch', async () => {
    const { session, seen } = fixture([csrf(), json(account), json({ ...account, id: other })]);
    await session.refresh();
    await expect(session.accountSecurity.sessions()).rejects.toMatchObject({ kind: 'csrf' });
    expect(session.getSnapshot()).toMatchObject({ status: 'unavailable', account: null, needsCheck: true });
    await expect(session.accountSecurity.sessions()).rejects.toMatchObject({ kind: 'canceled' });
    expect(seen.map(call => call.path)).toEqual(['/api/browser/auth/csrf', '/api/auth/me', '/api/auth/me']);
  });
  it('does not return a completed bound session page after cross-tab invalidation', async () => {
    let resolve!: (value: Response) => void;
    const pending = new Promise<Response>(done => { resolve = done; });
    const { session } = fixture([csrf(), json(account), json(account), json({ items: [], next_cursor: null }), pending, csrf(), json({ ...account, id: other })]);
    await session.refresh();
    const page = session.accountSecurity.sessions();
    // Wait until the post-page identity request is in flight.
    await new Promise(done => setTimeout(done, 0));
    await session.sessionChanged();
    resolve(json(account));
    await expect(page).rejects.toMatchObject({ kind: 'canceled' });
    expect(session.getSnapshot().account?.id).toBe(other);
  });
  it('clears stale React identity without writing or replaying when cookies silently changed owner', async () => {
    const { session, seen } = fixture([csrf(), json(account), csrf(), json({ ...account, id: other })]);
    await session.refresh();
    expect(await session.securityAction({ kind: 'delete-account', current_password: 'shared password', confirmation: 'DELETE' })).toBe(false);
    expect(session.getSnapshot()).toMatchObject({ status: 'unavailable', account: null, needsCheck: true, busy: false });
    expect(await session.securityAction({ kind: 'delete-account', current_password: 'shared password', confirmation: 'DELETE' })).toBe(false);
    expect(seen.map(call => call.init.method)).toEqual(['GET', 'GET', 'GET', 'GET']);
  });
  it.each([
    [json({ detail: 'Current password is incorrect.' }, 403)], [json({}, 429)], [json({}, 422)], [json({}, 409)], [json({}, 404)],
  ])('retains the owner for a confirmed rejected action', async response => {
    const { session } = fixture([csrf(), json(account), csrf(), json(account), response]);
    await session.refresh();
    expect(await session.securityAction({ kind: 'logout-all', current_password: 'private' })).toBe(false);
    expect(session.getSnapshot()).toMatchObject({ status: 'authenticated', account, needsCheck: false, busy: false });
  });
  it.each([json({}, 403), json({}, 200), new Error('offline')])('clears the owner and prevents replay for an uncertain result', async response => {
    const { session, seen } = fixture([csrf(), json(account), csrf(), json(account), response]);
    await session.refresh();
    expect(await session.securityAction({ kind: 'logout-all', current_password: 'private' })).toBe(false);
    expect(session.getSnapshot()).toMatchObject({ status: 'unavailable', account: null, needsCheck: true });
    expect(await session.securityAction({ kind: 'logout-all', current_password: 'private' })).toBe(false);
    expect(seen).toHaveLength(5);
  });
  it('preserves identity for another session revoke and clears identity for current revoke', async () => {
    const { session } = fixture([csrf(), json(account), csrf(), json(account), noContent(), json(account), csrf(), json(account), noContent(), json({}, 401)]);
    await session.refresh();
    expect(await session.securityAction({ kind: 'revoke', sessionId: other, current: false })).toBe(true);
    expect(session.getSnapshot().account).toEqual(account);
    expect(await session.securityAction({ kind: 'revoke', sessionId: id, current: true })).toBe(true);
    expect(session.getSnapshot()).toMatchObject({ status: 'anonymous', account: null, needsCheck: false });
  });
  it.each([
    [false, true], [true, false],
  ])('uses post-revoke identity instead of a stale current flag %s', async (staleCurrent, actuallySignedOut) => {
    const { session, seen } = fixture([csrf(), json(account), csrf(), json(account), noContent(), actuallySignedOut ? json({}, 401) : json(account)]);
    await session.refresh();
    expect(await session.securityAction({ kind: 'revoke', sessionId: other, current: staleCurrent })).toBe(true);
    expect(session.getSnapshot()).toMatchObject(actuallySignedOut ? { status: 'anonymous', account: null, needsCheck: false } : { status: 'authenticated', account, needsCheck: false });
    expect(seen.at(-1)?.path).toBe('/api/auth/me');
  });
  it.each([json({ ...account, id: other }), new Error('offline after delete'), json({ malformed: true }), json({}, 429)])('clears private state when post-revoke identity cannot be confirmed', async response => {
    const { session, seen } = fixture([csrf(), json(account), csrf(), json(account), noContent(), response]);
    await session.refresh();
    expect(await session.securityAction({ kind: 'revoke', sessionId: other, current: false })).toBe(false);
    expect(session.getSnapshot()).toMatchObject({ status: 'unavailable', account: null, needsCheck: true });
    expect(seen.filter(call => call.init.method === 'DELETE')).toHaveLength(1);
  });
  it('shares a synchronous lock with logout and ignores completion after a cross-tab change', async () => {
    let resolve!: (value: Response) => void;
    const pending = new Promise<Response>(done => { resolve = done; });
    const { session, seen } = fixture([csrf(), json(account), csrf(), json(account), pending, json(account)]);
    await session.refresh();
    const action = session.securityAction({ kind: 'revoke', sessionId: other, current: false });
    expect(session.getSnapshot().busy).toBe(true);
    expect(await session.logout()).toBe(false);
    await session.sessionChanged();
    resolve(noContent());
    expect(await action).toBe(false);
    expect(session.getSnapshot()).toMatchObject({ status: 'unavailable', account: null, needsCheck: true, busy: false });
    expect(seen).toHaveLength(6);
  });
  it('does not restore a login owner after a cross-tab change', async () => {
    let resolve!: (value: Response) => void;
    const pending = new Promise<Response>(done => { resolve = done; });
    const { session } = fixture([pending, json(account)]);
    const action = session.login({ email: account.email, password: 'private' });
    await session.sessionChanged();
    resolve(csrf());
    expect(await action).toBe(false);
    expect(session.getSnapshot()).toMatchObject({ account: null, needsCheck: true });
  });
  it.each([
    { kind: 'logout-all' as const, current_password: 'private' },
    { kind: 'change-password' as const, current_password: 'private', new_password: 'new private password' },
    { kind: 'delete-account' as const, current_password: 'private', confirmation: 'DELETE' as const },
  ])('clears authenticated state on a confirmed all-session action', async input => {
    const { session, seen } = fixture([csrf(), json(account), csrf(), json(account), noContent()]);
    await session.refresh();
    expect(await session.securityAction(input)).toBe(true);
    expect(session.getSnapshot()).toMatchObject({ status: 'anonymous', account: null, busy: false, needsCheck: false });
    expect(seen).toHaveLength(5);
  });
});
