import { describe, expect, it } from 'vitest';
import { createBrowserAuthClient } from '../src/lib/browser-auth';
import { createAuthSession } from '../src/lib/auth-session';

const account = { id: '06f64a44-2504-44f0-8dce-de052dcb1f43', email: 'member@example.com', role: 'MEMBER', status: 'ACTIVE', created_at: '2026-10-19T10:00:00Z' };
const credentials = { email: 'member@example.com', password: 'a long private passphrase' };
const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
const csrf = () => json({ csrf_token: 'signed-csrf' });
function setup(responses: (Response | Promise<Response> | Error)[]) {
  const paths: string[] = [];
  const client = createBrowserAuthClient({ origin: () => 'https://localhost', transport: async path => {
    paths.push(String(path));
    const next = responses.shift();
    if (next instanceof Error) throw next;
    if (!next) throw Error('Unexpected request');
    return next;
  } });
  return { session: createAuthSession(client), paths };
}
describe('browser account state', () => {
  it('restores identity from cookies using bootstrap then me without storage', async () => {
    const { session, paths } = setup([csrf(), json(account)]);
    expect(session.getSnapshot().status).toBe('checking');
    await session.refresh();
    expect(session.getSnapshot()).toMatchObject({ status: 'authenticated', account, busy: false });
    expect(paths).toEqual(['/api/browser/auth/csrf', '/api/auth/me']);
  });
  it('clears stale identity and explains expiry after revocation', async () => {
    const { session } = setup([csrf(), json(account), csrf(), json({}, 401)]);
    await session.refresh(); await session.refresh();
    expect(session.getSnapshot()).toMatchObject({ status: 'anonymous', account: null });
    expect(session.getSnapshot().notice).toMatch(/signed out/);
  });
  it('locks a mutation synchronously and reboots security after successful login', async () => {
    let resolve!: (response: Response) => void;
    const delayed = new Promise<Response>(done => { resolve = done; });
    const { session, paths } = setup([delayed, json(account), csrf()]);
    const first = session.login(credentials);
    expect(session.getSnapshot().busy).toBe(true);
    expect(await session.login(credentials)).toBe(false);
    resolve(csrf());
    expect(await first).toBe(true);
    expect(session.getSnapshot()).toMatchObject({ status: 'authenticated', account, busy: false });
    expect(paths.filter(path => path.endsWith('/login'))).toHaveLength(1);
    expect(paths.at(-1)).toBe('/api/browser/auth/csrf');
  });
  it('signs in after registration, with a proof of its own', async () => {
    const { session, paths } = setup([csrf(), json(account, 201), csrf(), json(account), csrf()]);
    expect(await session.register(credentials)).toBe(true);
    expect(session.getSnapshot()).toMatchObject({ status: 'authenticated', account, busy: false });
    expect(paths.map(path => path.split('/').at(-1))).toEqual(['csrf', 'register', 'csrf', 'login', 'csrf']);
  });
  it.each([['refused', json({}, 429)], ['lost', new Error('connection lost')]])('asks for a sign-in when the one after registration is %s', async (_, answer) => {
    const { session, paths } = setup([csrf(), json(account, 201), csrf(), answer, csrf()]);
    expect(await session.register(credentials)).toBe(true);
    expect(session.getSnapshot()).toMatchObject({ status: 'anonymous', account: null, error: null, needsCheck: false, notice: 'Your account is ready. Now sign in.' });
    expect(paths.filter(path => path.endsWith('/register'))).toHaveLength(1);
  });
  it('does not sign in when the registration was refused', async () => {
    const { session, paths } = setup([csrf(), json({}, 409), csrf()]);
    expect(await session.register(credentials)).toBe(false);
    expect(paths.some(path => path.endsWith('/login'))).toBe(false);
  });
  it('ignores an old identity response arriving after logout', async () => {
    let resolve!: (response: Response) => void;
    const delayed = new Promise<Response>(done => { resolve = done; });
    const { session } = setup([csrf(), json(account), csrf(), delayed, csrf(), new Response(null, { status: 204 }), csrf()]);
    await session.refresh();
    const read = session.refresh();
    await new Promise(done => setTimeout(done, 0));
    await session.logout();
    resolve(json(account)); await read;
    expect(session.getSnapshot()).toMatchObject({ status: 'anonymous', account: null });
  });
  it('clears identity on a failed session check and permits an explicit new check', async () => {
    const { session } = setup([csrf(), json(account), new Error('private'), csrf(), json(account)]);
    await session.refresh(); await session.refresh();
    expect(session.getSnapshot()).toMatchObject({ status: 'unavailable', account: null });
    await session.refresh();
    expect(session.getSnapshot().account).toEqual(account);
  });
  it('does not retry an uncertain login and requires a session check before another attempt', async () => {
    const { session, paths } = setup([csrf(), new Error('connection lost')]);
    expect(await session.login(credentials)).toBe(false);
    expect(session.getSnapshot()).toMatchObject({ status: 'unavailable', account: null, needsCheck: true, error: { kind: 'uncertain' } });
    expect(await session.login(credentials)).toBe(false);
    expect(paths.filter(path => path.endsWith('/login'))).toHaveLength(1);
  });
  it('waits for a new session check after rejected CSRF and never automatically replays the mutation', async () => {
    const { session, paths } = setup([csrf(), json({}, 403), csrf(), json({}, 401), csrf(), json(account), csrf()]);
    expect(await session.login(credentials)).toBe(false);
    expect(session.getSnapshot()).toMatchObject({ needsCheck: true, error: { kind: 'csrf' } });
    expect(await session.login(credentials)).toBe(false);
    await session.refresh();
    expect(session.getSnapshot()).toMatchObject({ status: 'anonymous', needsCheck: false });
    expect(paths.filter(path => path.endsWith('/login'))).toHaveLength(1);
    expect(await session.login(credentials)).toBe(true);
    expect(paths.filter(path => path.endsWith('/login'))).toHaveLength(2);
  });
  it('blocks duplicate session checks until the pending read settles', async () => {
    let resolve!: (response: Response) => void;
    const delayed = new Promise<Response>(done => { resolve = done; });
    const { session, paths } = setup([delayed, json(account)]);
    const first = session.refresh();
    await session.refresh();
    expect(paths).toEqual(['/api/browser/auth/csrf']);
    resolve(csrf()); await first;
    expect(session.getSnapshot().account).toEqual(account);
  });
  it('does not retain a signed-in notice after an offline check followed by expiry', async () => {
    const { session } = setup([csrf(), json(account), csrf(), new Error('offline'), csrf(), json({}, 401)]);
    await session.login(credentials);
    await session.refresh();
    await session.refresh();
    expect(session.getSnapshot()).toMatchObject({ status: 'anonymous', account: null });
    expect(session.getSnapshot().notice).toMatch(/signed out/);
  });
});
