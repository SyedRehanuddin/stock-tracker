import { describe, expect, it, vi } from 'vitest';
import { createRecoveryClient, recoveryPathAllowed, verificationResponse } from '../src/lib/account-recovery';
import { parseRoute } from '../src/lib/model';
import { createBrowserAuthClient } from '../src/lib/browser-auth';
import { createAuthSession } from '../src/lib/auth-session';
import { parseLocalHttps } from '../dev/local-https';

const owner = '06f64a44-2504-44f0-8dce-de052dcb1f43';
const token = 'A'.repeat(43);
const offline = { email_verified: false, offline_only: true, delivery_enabled: false, offline_verified: false, verified_at: null };
const accepted = { message: 'If eligible, instructions will be delivered when authorized.', offline_only: true, delivery_enabled: false };
const json = (value: unknown, status = 200, headers = {}) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json', ...headers } });
function fixture(responses: Response[]) {
  const transport = vi.fn<typeof fetch>(async () => responses.shift()!);
  return { transport, client: createRecoveryClient({ transport, origin: () => 'https://localhost:5175' }) };
}
describe('offline account recovery boundary', () => {
  it('allows only exact fixed recovery methods and refuses query capability switches', () => {
    expect(recoveryPathAllowed('GET', '/api/browser/auth/verification')).toBe(true);
    expect(recoveryPathAllowed('POST', '/api/browser/auth/recovery/reset')).toBe(true);
    for (const method of ['GET', 'PUT', 'PATCH', 'DELETE', 'HEAD', undefined]) expect(recoveryPathAllowed(method, '/api/browser/auth/recovery/request')).toBe(false);
    for (const path of ['/api/browser/auth/verification?delivery_enabled=true', '/api/browser/auth/recovery/reset?token=' + token, '/api/browser/auth/verification/confirm/', '/api/browser/auth/recovery/send']) expect(recoveryPathAllowed('POST', path)).toBe(false);
  });
  it('does not accept real verification, enabled delivery, extra token fields or inconsistent offline proof', () => {
    expect(verificationResponse(offline)).toEqual(offline);
    for (const bad of [{ ...offline, email_verified: true }, { ...offline, delivery_enabled: true }, { ...offline, token }, { ...offline, offline_verified: true }]) expect(() => verificationResponse(bad)).toThrow();
  });
  it('fetches a fresh bounded CSRF proof for each write and confines secrets to POST bodies', async () => {
    const { client, transport } = fixture([json({ csrf_token: 'fresh-one' }), json(accepted, 202), json({ csrf_token: 'fresh-two' }), new Response(null, { status: 204 })]);
    await client.requestRecovery('member@example.com');
    await client.resetPassword({ email: 'member@example.com', token, new_password: 'a sufficiently long password' });
    expect(transport.mock.calls.map(([path]) => path)).toEqual(['/api/browser/auth/csrf', '/api/browser/auth/recovery/request', '/api/browser/auth/csrf', '/api/browser/auth/recovery/reset']);
    const write = transport.mock.calls[3][1]!;
    expect(write).toMatchObject({ method: 'POST', credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy: 'same-origin' });
    expect(write.headers).toMatchObject({ 'X-CSRF-Token': 'fresh-two' });
    expect(JSON.parse(String(write.body)).token).toBe(token);
    expect(transport.mock.calls.every(([path]) => !String(path).includes(token))).toBe(true);
  });
  it('fences verification reads and writes on owner switches before and after the operation', async () => {
    const me = { id: owner };
    const { client, transport } = fixture([json(me), json(offline), json({ id: owner.replace(/^0/, '1') })]);
    await expect(client.verification(owner)).rejects.toMatchObject({ kind: 'csrf' });
    expect(transport).toHaveBeenCalledTimes(3);
    const second = fixture([json({ csrf_token: 'fresh' }), json({ id: owner.replace(/^0/, '1') })]);
    await expect(second.client.confirmVerification(owner, token)).rejects.toMatchObject({ kind: 'csrf' });
    expect(second.transport.mock.calls.some(([path]) => path === '/api/browser/auth/verification/confirm')).toBe(false);
  });
  it('does not retry uncertain writes or reveal server detail; rate limits retain bounded Retry-After', async () => {
    const { client, transport } = fixture([json({ csrf_token: 'fresh' }), json({ detail: token }, 500)]);
    await expect(client.requestRecovery('member@example.com')).rejects.toMatchObject({ kind: 'uncertain' });
    expect(transport).toHaveBeenCalledTimes(2);
    const limited = fixture([json({ csrf_token: 'fresh' }), json({ detail: token }, 429, { 'Retry-After': '9999999' })]);
    await expect(limited.client.requestRecovery('member@example.com')).rejects.toMatchObject({ kind: 'rate-limited', retryAfterSeconds: 86400 });
  });
  it('fails closed for disabled delivery, malformed/oversized JSON and insecure origins', async () => {
    const disabled = fixture([json({ csrf_token: 'fresh' }), json({ detail: token }, 503)]);
    await expect(disabled.client.requestRecovery('member@example.com')).rejects.toMatchObject({ kind: 'unavailable' });
    const oversized = fixture([json({ csrf_token: 'x'.repeat(5000) })]);
    await expect(oversized.client.requestRecovery('member@example.com')).rejects.toMatchObject({ kind: 'invalid-response' });
    expect(oversized.transport).toHaveBeenCalledTimes(1);
    const transport = vi.fn<typeof fetch>();
    await expect(createRecoveryClient({ transport, origin: () => 'http://localhost:5173' }).requestRecovery('member@example.com')).rejects.toMatchObject({ kind: 'https-required' });
    expect(transport).not.toHaveBeenCalled();
  });
  it('rejects malformed token/password drafts locally and routes no token-bearing URL', async () => {
    const { client, transport } = fixture([]);
    await expect(client.resetPassword({ email: 'member@example.com', token: 'bad', new_password: 'short' })).rejects.toMatchObject({ kind: 'validation' });
    expect(transport).not.toHaveBeenCalled();
    for (const page of ['recover', 'reset-password', 'verify-email']) expect(parseRoute('#/' + page)).toEqual({ page });
    expect(parseRoute('#/reset-password?token=' + token)).toEqual({ page: 'not-found' });
  });
  it('requires confirmation to actually record an offline proof without ever enabling real ownership', async () => {
    const { client } = fixture([json({ csrf_token: 'fresh' }), json({ id: owner }), json(offline), json({ id: owner })]);
    await expect(client.confirmVerification(owner, token)).rejects.toMatchObject({ kind: 'invalid-response' });
  });
  it('bounds streamed JSON and forbids nonempty reset acknowledgements', async () => {
    const oversized = new Response(new ReadableStream({ start(controller) { controller.enqueue(new TextEncoder().encode(' '.repeat(4097))); controller.close(); } }), { headers: { 'Content-Type': 'application/json' } });
    const first = fixture([oversized]);
    await expect(first.client.requestRecovery('member@example.com')).rejects.toMatchObject({ kind: 'invalid-response' });
    const nonempty = new Response(null, { status: 204 });
    Object.defineProperty(nonempty, 'body', { value: new ReadableStream({ start(controller) { controller.enqueue(new Uint8Array([65])); controller.close(); } }) });
    const second = fixture([json({ csrf_token: 'fresh' }), nonempty]);
    await expect(second.client.resetPassword({ email: 'member@example.com', token, new_password: 'a sufficiently long password' })).rejects.toMatchObject({ kind: 'invalid-response' });
  });
  it('the deadline includes stalled response bodies and never retries', async () => {
    vi.useFakeTimers();
    try {
      const stalled = new Response(new ReadableStream({ start() {} }), { headers: { 'Content-Type': 'application/json' } });
      const { client, transport } = fixture([stalled]);
      const result = client.requestRecovery('member@example.com').catch(error => error);
      await vi.advanceTimersByTimeAsync(15001);
      expect(await result).toMatchObject({ kind: 'uncertain' });
      expect(transport).toHaveBeenCalledTimes(1);
    } finally { vi.useRealTimers(); }
  });
  it('clears cached identity after successful reset, refreshes cookies, and never logs in automatically', async () => {
    const queue = [json({ csrf_token: 'before' }), json({ id: owner, email: 'member@example.com', role: 'MEMBER', status: 'ACTIVE', created_at: '2026-10-29T00:00:00Z' }), json({ csrf_token: 'after' }), json({}, 401)];
    const transport = vi.fn<typeof fetch>(async () => queue.shift()!);
    const session = createAuthSession(createBrowserAuthClient({ transport, origin: () => 'https://localhost:5175' }));
    await session.refresh();
    expect(session.getSnapshot().account?.id).toBe(owner);
    await session.recoveryCompleted();
    expect(session.getSnapshot()).toMatchObject({ status: 'anonymous', account: null, needsCheck: false });
    expect(session.getSnapshot().notice).toContain('Password saved');
    expect(session.getSnapshot().notice).not.toContain('Telegram');
    expect(transport.mock.calls.some(([path]) => String(path).endsWith('/login'))).toBe(false);
  });
  it('rejects missing verification owners before a write instead of treating them as anonymous recovery', async () => {
    const { client, transport } = fixture([json({ csrf_token: 'fresh' }), json(accepted, 202)]);
    await expect(client.requestVerification('')).rejects.toMatchObject({ kind: 'blocked' });
    expect(transport).not.toHaveBeenCalled();
  });
  it('unknown delivery environment flags cannot activate HTTPS proxying or enter a reset request', async () => {
    expect(parseLocalHttps({ STOCKTRACKER_EMAIL_DELIVERY: '1', STOCKTRACKER_RECOVERY_ENABLED: '1', VITE_DELIVERY_ENABLED: 'true' })).toBeNull();
    const { client, transport } = fixture([json({ csrf_token: 'fresh' }), new Response(null, { status: 204 })]);
    const input = { email: 'member@example.com', token, new_password: 'a sufficiently long password', delivery_enabled: true, offline_only: false };
    await client.resetPassword(input);
    expect(JSON.parse(String(transport.mock.calls[1][1]?.body))).toEqual({ email: input.email, token, new_password: input.new_password });
  });
});
