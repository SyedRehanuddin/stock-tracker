import { AuthError, validateCredentials } from './browser-auth';
import { recoveryPathAllowed } from './account-recovery-paths';
export { recoveryPathAllowed } from './account-recovery-paths';

export interface VerificationStatus { email_verified: false; offline_only: true; delivery_enabled: false; offline_verified: boolean; verified_at: string | null }
const message = 'If eligible, instructions will be delivered when authorized.';
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value);
const invalid = () => new AuthError('invalid-response', 'The offline account response could not be confirmed. Check the status before trying again.');
export function verificationResponse(value: unknown): VerificationStatus {
  if (!record(value) || Object.keys(value).sort().join(',') !== 'delivery_enabled,email_verified,offline_only,offline_verified,verified_at' || value.email_verified !== false || value.offline_only !== true || value.delivery_enabled !== false || typeof value.offline_verified !== 'boolean' || (value.offline_verified ? typeof value.verified_at !== 'string' || value.verified_at.length > 40 || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/.test(value.verified_at) || !Number.isFinite(Date.parse(value.verified_at)) : value.verified_at !== null)) throw invalid();
  return { email_verified: false, offline_only: true, delivery_enabled: false, offline_verified: value.offline_verified, verified_at: value.verified_at as string | null };
}
function acceptedResponse(value: unknown): void {
  if (!record(value) || Object.keys(value).sort().join(',') !== 'delivery_enabled,message,offline_only' || value.message !== message || value.offline_only !== true || value.delivery_enabled !== false) throw invalid();
}
function validToken(value: string): string {
  if (typeof value !== 'string' || !/^[A-Za-z0-9_-]{43}$/.test(value)) throw new AuthError('validation', 'Enter the complete 43-character code manually. Codes are never read from a link.');
  return value;
}
function requireOwner(owner: unknown): asserts owner is string {
  if (typeof owner !== 'string' || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(owner)) throw new AuthError('blocked', 'Check your signed-in account first.');
}
/** No generic URL, method, header or delivery switch is exposed to callers. */
export function createRecoveryClient({ transport = fetch, origin = () => globalThis.location?.origin ?? '' }: { transport?: typeof fetch; origin?: () => string } = {}) {
  async function send(path: string, method: 'GET' | 'POST', signal: AbortSignal, body?: Record<string, string>, proof?: string): Promise<unknown> {
    let secure = false;
    try { const url = new URL(origin()); secure = url.protocol === 'https:' && url.origin === origin() && !url.username && !url.password; } catch { /* Fail closed. */ }
    if (!secure) throw new AuthError('https-required', 'Open the trusted HTTPS address for account recovery.');
    if (!recoveryPathAllowed(method, path) && !(method === 'GET' && ['/api/browser/auth/csrf', '/api/auth/me'].includes(path))) throw new AuthError('blocked', 'This account operation is not enabled.');
    signal.throwIfAborted();
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (path === '/api/browser/auth/csrf') headers['X-StockTracker-CSRF'] = 'bootstrap';
    if (method === 'POST') { if (!proof) throw new AuthError('csrf', 'Check your session before another attempt.'); headers['Content-Type'] = 'application/json'; headers['X-CSRF-Token'] = proof; }
    const response = await transport(path, { method, headers, credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy: 'same-origin', signal, ...(method === 'POST' ? { body: JSON.stringify(body ?? {}) } : {}) });
    if (!response.ok) {
      void response.body?.cancel().catch(() => {});
      if (response.status === 401) throw new AuthError('session-expired', 'Your session expired or was revoked. Sign in again.');
      if (response.status === 403) throw new AuthError('csrf', 'The security check was rejected. Check your session before a deliberate retry.');
      if (response.status === 400) throw new AuthError('validation', 'This code is invalid, expired or already used. Request another code when delivery is authorized.');
      if ([413, 422].includes(response.status)) throw new AuthError('validation', 'Check the email, code and password. New passwords need 15–128 characters.');
      if (response.status === 503) throw new AuthError('unavailable', 'Real email delivery is disabled. No email was sent. Check status before a manual retry.');
      if (response.status === 429) {
        const raw = response.headers.get('Retry-After');
        const seconds = raw && /^\d+$/.test(raw) ? Number(raw) : raw ? Math.ceil((Date.parse(raw) - Date.now()) / 1000) : 60;
        const retry = Number.isFinite(seconds) ? Math.max(1, Math.min(86400, seconds)) : 60;
        throw new AuthError('rate-limited', `Too many attempts. Wait ${retry} seconds before a manual retry.`, retry);
      }
      throw new AuthError(method === 'POST' ? 'uncertain' : 'unavailable', method === 'POST' ? 'The action may have completed. Check status before another attempt. It was not retried.' : 'Could not check the offline account status. Try checking again.');
    }
    const expected = path.endsWith('/request') ? 202 : path.endsWith('/reset') ? 204 : 200;
    if (response.status !== expected || expected !== 204 && response.headers.get('content-type')?.split(';')[0].trim().toLowerCase() !== 'application/json') throw invalid();
    const length = response.headers.get('content-length');
    const max = expected === 204 ? 0 : 4096;
    if (length !== null && (!/^\d+$/.test(length) || Number(length) > max)) { void response.body?.cancel().catch(() => {}); throw invalid(); }
    if (!response.body) { if (expected === 204) return undefined; throw invalid(); }
    const reader = response.body.getReader(), chunks: Uint8Array[] = [];
    let size = 0, complete = false;
    let abort!: () => void;
    const canceled = new Promise<never>((_, reject) => { abort = () => reject(signal.reason); signal.addEventListener('abort', abort, { once: true }); if (signal.aborted) abort(); });
    try {
      while (true) {
        const { done, value } = await Promise.race([reader.read(), canceled]);
        signal.throwIfAborted();
        if (done) { complete = true; break; }
        size += value.byteLength;
        if (size > max) throw invalid();
        chunks.push(value);
      }
      if (expected === 204) return undefined;
      const bytes = new Uint8Array(size); let offset = 0;
      for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
      try { return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)); } catch { throw invalid(); }
    } finally {
      signal.removeEventListener('abort', abort);
      if (!complete) void reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  }
  async function operation<T>(write: boolean, signal: AbortSignal | undefined, run: (signal: AbortSignal) => Promise<T>): Promise<T> {
    const deadline = new AbortController();
    const timer = setTimeout(() => deadline.abort(), 15000);
    const combined = signal ? AbortSignal.any([signal, deadline.signal]) : deadline.signal;
    try { return await run(combined); }
    catch (error) {
      if (error instanceof AuthError) throw error;
      if (signal?.aborted) throw new AuthError(write ? 'uncertain' : 'canceled', write ? 'The action may have completed. Check status before another attempt. It was not retried.' : 'The account check was canceled.');
      throw new AuthError(write ? 'uncertain' : 'unavailable', write ? 'The action may have completed. Check status before another attempt. It was not retried.' : 'The account check could not complete. Try checking again.');
    } finally { clearTimeout(timer); }
  }
  async function confirmOwner(owner: string, signal: AbortSignal) {
    requireOwner(owner);
    const value = await send('/api/auth/me', 'GET', signal);
    if (!record(value) || value.id !== owner) throw new AuthError('csrf', 'Your signed-in account changed. Check your session before another action.');
  }
  async function write(path: string, body: Record<string, string>, owner?: string, signal?: AbortSignal) {
    if (path.startsWith('/api/browser/auth/verification')) requireOwner(owner);
    return operation(true, signal, async current => {
      const csrf = await send('/api/browser/auth/csrf', 'GET', current);
      if (!record(csrf) || Object.keys(csrf).join(',') !== 'csrf_token' || typeof csrf.csrf_token !== 'string' || !/^[^\s]{1,4096}$/.test(csrf.csrf_token)) throw invalid();
      if (owner) await confirmOwner(owner, current);
      const result = await send(path, 'POST', current, body, csrf.csrf_token);
      if (owner) await confirmOwner(owner, current);
      return result;
    });
  }
  return {
    verification: (owner: string, signal?: AbortSignal) => operation(false, signal, async current => { await confirmOwner(owner, current); const result = verificationResponse(await send('/api/browser/auth/verification', 'GET', current)); await confirmOwner(owner, current); return result; }),
    requestVerification: async (owner: string, signal?: AbortSignal) => acceptedResponse(await write('/api/browser/auth/verification/request', {}, owner, signal)),
    confirmVerification: async (owner: string, token: string, signal?: AbortSignal) => { const result = verificationResponse(await write('/api/browser/auth/verification/confirm', { token: validToken(token) }, owner, signal)); if (!result.offline_verified) throw invalid(); return result; },
    requestRecovery: async (email: string, signal?: AbortSignal) => { const normalized = validateCredentials({ email, password: 'temporary-validation-only' }, false).email; acceptedResponse(await write('/api/browser/auth/recovery/request', { email: normalized }, undefined, signal)); },
    resetPassword: async (input: { email: string; token: string; new_password: string }, signal?: AbortSignal) => { const credentials = validateCredentials({ email: input.email, password: input.new_password }, true); await write('/api/browser/auth/recovery/reset', { email: credentials.email, token: validToken(input.token), new_password: credentials.password }, undefined, signal); },
  };
}
