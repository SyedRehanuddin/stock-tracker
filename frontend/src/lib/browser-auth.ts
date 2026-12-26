import { createTracker, type TrackerSend } from './tracker';
import { trackerPathAllowed } from './tracker-paths';
import { accountSecurityPathAllowed, accountSecurityRequest, accountSessionsPath, boundedAccountSecurityJson, LEAST, sessionPageResponse, type AccountSecurityAction } from './account-security';

export type AuthErrorKind = 'https-required' | 'blocked' | 'invalid-credentials' | 'session-expired' | 'csrf' | 'rate-limited' | 'duplicate' | 'validation' | 'unavailable' | 'uncertain' | 'invalid-response' | 'canceled' | 'not-found' | 'conflict' | 'reauthentication';
export class AuthError extends Error {
  override name = 'AuthError';
  readonly occurredAt = Date.now();
  constructor(public readonly kind: AuthErrorKind, message: string, public readonly retryAfterSeconds?: number) { super(message); }
}
export interface Credentials { email: string; password: string }
export interface AccountResponse { id: string; email: string; role: 'MEMBER' | 'ADMIN'; status: 'ACTIVE' | 'DISABLED'; created_at: string }
export const NEEDS = `A new password needs ${LEAST} to 128 characters.`;
/** The line under the field for a new password. */
export const passwordHelp = (length: number) => length === 0 ? `At least ${LEAST} characters.` : length < LEAST ? `${LEAST - length} more ${length === LEAST - 1 ? 'character' : 'characters'} to go.` : 'Long enough.';
/** The server knows which passwords are too common, and says so in words. */
export async function refusal(response: Response, otherwise: string): Promise<AuthError> {
  const body = await boundedAccountSecurityJson(response, 256).catch(() => null) as { detail?: unknown } | null;
  return new AuthError('validation', typeof body?.detail === 'string' && body.detail.startsWith('Many people use this password') ? body.detail : otherwise);
}
export function validateCredentials(input: Credentials, register: boolean): Credentials {
  const email = input.email.trim().toLowerCase();
  const [local, domain, extra] = email.split('@');
  if (extra !== undefined || email.length > 254 || !local || local.length > 64 || !/^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+$/.test(local) || local.startsWith('.') || local.endsWith('.') || local.includes('..') || !domain || !domain.includes('.') || !domain.split('.').every(part => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(part))) {
    throw new AuthError('validation', 'Enter a valid email address.');
  }
  const count = Array.from(input.password).length;
  if (count < (register ? LEAST : 1) || count > 128 || Array.from(input.password).some(character => character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127) || /[\uD800-\uDFFF]/u.test(input.password) || (register && !input.password.trim())) {
    throw new AuthError('validation', register ? `Use a password of ${LEAST} to 128 characters.` : 'Enter your password.');
  }
  return { email, password: input.password };
}
const object = (value: unknown): value is Record<string, unknown> => value !== null && typeof value === 'object';
const invalid = () => new AuthError('invalid-response', 'Something went wrong on our side. Reload the page and try again.');
function accountResponse(value: unknown): AccountResponse {
  if (!object(value) || typeof value.id !== 'string' || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(value.id) || typeof value.email !== 'string' || value.email.length > 254 || !value.email.includes('@') || !['MEMBER', 'ADMIN'].includes(String(value.role)) || value.status !== 'ACTIVE' || typeof value.created_at !== 'string' || !Number.isFinite(Date.parse(value.created_at))) throw invalid();
  // Copy only the account contract; unexpected fields never enter React state.
  return { id: value.id, email: value.email, role: value.role as AccountResponse['role'], status: 'ACTIVE', created_at: value.created_at };
}
async function requireEmptyAccountBody(response: Response, signal: AbortSignal): Promise<void> {
  signal.throwIfAborted();
  if (!response.body) return;
  // Chromium can expose an empty stream for HTTP204. Verify zero observable
  // bytes, with the same request deadline, instead of requiring body===null.
  const reader = response.body.getReader();
  let complete = false;
  let abort!: () => void;
  const canceled = new Promise<never>((_, reject) => {
    abort = () => reject(signal.reason);
    signal.addEventListener('abort', abort, { once: true });
    if (signal.aborted) abort();
  });
  try {
    while (true) {
      const { done, value } = await Promise.race([reader.read(), canceled]);
      signal.throwIfAborted();
      if (done) { complete = true; return; }
      if (value.byteLength) throw invalid();
    }
  } finally {
    signal.removeEventListener('abort', abort);
    if (!complete) void reader.cancel().catch(() => { /* No response body is retained. */ });
    reader.releaseLock();
  }
}

/** Cookie credentials stay server-managed. The CSRF proof lives only in this closure.
 * Future owner API methods must explicitly extend the method/path allowlist and
 * validate their response; no generic URL, header, or credential overrides exist.
 */
export function createBrowserAuthClient({ transport = fetch, origin = () => globalThis.location?.origin ?? '' }: { transport?: typeof fetch; origin?: () => string } = {}) {
  let csrfToken: string | null = null;
  function requireHttps() {
    let valid = false;
    try { const current = new URL(origin()); valid = current.protocol === 'https:' && current.origin === origin() && !current.username && !current.password; } catch { /* fail closed */ }
    if (!valid) throw new AuthError('https-required', 'Accounts need the secure address, which starts with https. The demo works here.');
  }
  async function send(path: string, method: 'GET' | 'POST' | 'DELETE', body?: Credentials | Record<string, string>, signal?: AbortSignal): Promise<unknown> {
    requireHttps();
    const allowed = method === 'GET' ? ['/api/browser/auth/csrf', '/api/auth/me'] : method === 'POST' ? ['/api/browser/auth/login', '/api/browser/auth/register', '/api/browser/auth/logout'] : [];
    const securityOperation = accountSecurityPathAllowed(method, path);
    if (!allowed.includes(path) && !securityOperation) throw new AuthError('blocked', 'This account API operation is not enabled.');
    if (signal?.aborted) throw new AuthError('canceled', 'The account check was canceled.');
    const mutation = method !== 'GET';
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (path === '/api/browser/auth/csrf') headers['X-StockTracker-CSRF'] = 'bootstrap';
    if (mutation) {
      if (!csrfToken) throw new AuthError('csrf', 'Reload the page and try again.');
      headers['X-CSRF-Token'] = csrfToken;
      headers['Content-Type'] = 'application/json';
    }
    const timeout = AbortSignal.timeout(12000);
    const requestSignal = signal ? AbortSignal.any([signal, timeout]) : timeout;
    try {
      const response = await transport(path, { method, headers, credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy: 'same-origin', signal: requestSignal, ...(mutation ? { body: JSON.stringify(body ?? {}) } : {}) });
      if (!response.ok) {
        if (response.status === 401) { csrfToken = null; throw new AuthError(path === '/api/browser/auth/login' ? 'invalid-credentials' : 'session-expired', path === '/api/browser/auth/login' ? 'The email or password is incorrect.' : 'You have been signed out. Sign in again.'); }
        if (response.status === 403) {
          csrfToken = null;
          if (securityOperation && method === 'POST' && response.headers.get('content-type')?.split(';')[0].trim().toLowerCase() === 'application/json') {
            try {
              const detail = await boundedAccountSecurityJson(response, 256);
              if (object(detail) && Object.keys(detail).length === 1 && detail.detail === 'Current password is incorrect.') throw new AuthError('reauthentication', 'That isn’t your current password. Try again.');
            } catch (error) { if (error instanceof AuthError) throw error; }
          }
          throw new AuthError('csrf', 'The security check expired. Try again.');
        }
        if (securityOperation && response.status === 404) throw new AuthError('not-found', 'That browser is already signed out. Reload the page.');
        if (securityOperation && response.status === 409) throw new AuthError('conflict', 'Choose a new password that is different from the old one.');
        if (securityOperation && [413, 422].includes(response.status)) throw await refusal(response, `Check what you typed. ${NEEDS}`);
        if (response.status === 409) throw new AuthError('duplicate', 'An account with that email already exists. Try signing in.');
        if (response.status === 422) throw await refusal(response, `Check your email and password. ${NEEDS}`);
        if (response.status === 429) {
          const raw = response.headers.get('Retry-After');
          // A limit for the whole day has no countdown. The server says in words what to do instead.
          if (raw === null && path === '/api/browser/auth/register') {
            const body: unknown = await response.json().catch(() => null);
            throw new AuthError('rate-limited', object(body) && typeof body.detail === 'string' && body.detail.length <= 300 ? body.detail : 'Too many accounts were made today. Try again tomorrow.');
          }
          const seconds = raw && /^\d+$/.test(raw) ? Number(raw) : raw ? Math.ceil((Date.parse(raw) - Date.now()) / 1000) : 60;
          const retry = Number.isFinite(seconds) ? Math.max(1, Math.min(86400, seconds)) : 60;
          throw new AuthError('rate-limited', `Too many tries. Try again in ${retry > 90 ? `${Math.ceil(retry / 60)} minutes` : `${retry} seconds`}.`, retry);
        }
        throw new AuthError(mutation ? 'uncertain' : 'unavailable', mutation ? 'No answer came back, so this may or may not have worked. Try again.' : 'The site did not answer. It can take a minute to wake up. Try again.');
      }
      if (securityOperation && mutation) {
        if (response.status !== 204) throw invalid();
        await requireEmptyAccountBody(response, requestSignal);
        return undefined;
      }
      if (response.status === 204 && path === '/api/browser/auth/logout') return undefined;
      if (response.status !== (path === '/api/browser/auth/register' ? 201 : 200) || response.headers.get('content-type')?.split(';')[0].trim().toLowerCase() !== 'application/json') throw invalid();
      if (securityOperation) {
        try { return await boundedAccountSecurityJson(response); } catch { throw invalid(); }
      }
      try { return await response.json(); } catch { throw invalid(); }
    } catch (error) {
      if (error instanceof AuthError) throw error;
      if (!mutation && signal?.aborted) throw new AuthError('canceled', 'The account check was canceled.');
      throw new AuthError(mutation ? 'uncertain' : 'unavailable', mutation ? 'No answer came back, so this may or may not have worked. Try again.' : 'The site could not be reached. Check your connection and try again.');
    }
  }
  async function bootstrap(signal?: AbortSignal): Promise<void> {
    csrfToken = null;
    const data = await send('/api/browser/auth/csrf', 'GET', undefined, signal);
    if (!object(data) || typeof data.csrf_token !== 'string' || !data.csrf_token || data.csrf_token.length > 4096 || /\s/u.test(data.csrf_token)) throw invalid();
    if (signal?.aborted) throw new AuthError('canceled', 'The account check was canceled.');
    csrfToken = data.csrf_token;
  }
  /** Tracker calls. The server writes these messages for people, so they are shown as they are. */
  const trackerSend: TrackerSend = async (method, path, body, signal) => {
    requireHttps();
    if (!trackerPathAllowed(method, path)) throw new AuthError('blocked', 'This action is not available.');
    const mutation = method !== 'GET';
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (mutation) {
      await bootstrap(signal);
      headers['X-CSRF-Token'] = csrfToken!;
      headers['Content-Type'] = 'application/json';
    }
    // These two wait for the shop's page to be read. That takes the server up to seven minutes on a bad day.
    const timeout = AbortSignal.timeout(/\/(check|shops\/find)$/.test(path) ? 480_000 : 30_000);
    let response: Response;
    try {
      response = await transport(path, { method, headers, credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy: 'same-origin', signal: signal ? AbortSignal.any([signal, timeout]) : timeout, ...(mutation ? { body: JSON.stringify(body ?? {}) } : {}) });
    } catch {
      if (signal?.aborted) throw new AuthError('canceled', 'The request was canceled.');
      throw new AuthError(mutation ? 'uncertain' : 'unavailable', mutation ? 'No answer came back, so this may or may not have been saved. Reload to see.' : 'The server could not be reached. Check your connection and try again.');
    } finally { if (mutation) csrfToken = null; }
    if (response.status === 204) return undefined;
    let data: unknown;
    try { data = await response.json(); } catch { data = null; }
    if (response.ok) return data;
    const detail = object(data) && typeof data.detail === 'string' ? data.detail : null;
    if (response.status === 401) throw new AuthError('session-expired', 'You have been signed out. Sign in again.');
    if (response.status === 403) throw new AuthError('csrf', 'The security check expired. Reload the page and try again.');
    if (response.status === 404) throw new AuthError('not-found', detail ?? 'This product is no longer on your list.');
    if (response.status === 409) throw new AuthError('conflict', detail ?? 'That could not be saved.');
    if (response.status === 422) throw new AuthError('validation', detail ?? 'Please check what you typed.');
    if (response.status === 429) throw new AuthError('rate-limited', detail ?? 'Too many tries. Wait a little and try again.');
    throw new AuthError('unavailable', detail?.startsWith('Authentication service') || detail?.startsWith('Browser service') || !detail ? 'The server had a problem. Try again in a minute.' : detail);
  };
  async function request(path: string, signal?: AbortSignal): Promise<AccountResponse> {
    if (path !== '/api/auth/me') throw new AuthError('blocked', 'This account API operation is not enabled.');
    return accountResponse(await send(path, 'GET', undefined, signal));
  }
  async function confirmOwner(expectedOwnerId: string, signal?: AbortSignal): Promise<void> {
    if (typeof expectedOwnerId !== 'string' || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(expectedOwnerId)) throw new AuthError('csrf', 'Reload the page and sign in again.');
    let account: AccountResponse;
    try { account = await request('/api/auth/me', signal); }
    catch (error) {
      if (error instanceof AuthError && ['session-expired', 'canceled'].includes(error.kind)) throw error;
      throw new AuthError('csrf', 'Reload the page and sign in again.');
    }
    if (signal?.aborted) throw new AuthError('canceled', 'The account identity check was canceled.');
    if (account.id !== expectedOwnerId) throw new AuthError('csrf', 'You are signed in with another account now. Reload the page.');
  }
  async function credentialsAction(kind: 'login' | 'register', input: Credentials): Promise<AccountResponse> {
    const validated = validateCredentials(input, kind === 'register');
    await bootstrap();
    try { return accountResponse(await send('/api/browser/auth/' + kind, 'POST', validated)); }
    finally { csrfToken = null; }
  }
  return {
    bootstrap, request, me: (signal?: AbortSignal) => request('/api/auth/me', signal),
    accountSecurity: {
      sessions: async (expectedOwnerId: string, cursor?: string | null, signal?: AbortSignal) => {
        let path: string;
        try { path = accountSessionsPath(cursor); } catch { throw new AuthError('validation', 'Reload the page and try again.'); }
        await confirmOwner(expectedOwnerId, signal);
        const data = await send(path, 'GET', undefined, signal);
        if (signal?.aborted) throw new AuthError('canceled', 'The session list request was canceled.');
        let page;
        try { page = sessionPageResponse(data); } catch { throw invalid(); }
        await confirmOwner(expectedOwnerId, signal);
        return page;
      },
    },
    securityAction: async (action: AccountSecurityAction, expectedOwnerId: string) => {
      let request: ReturnType<typeof accountSecurityRequest>;
      try { request = accountSecurityRequest(action); } catch { throw new AuthError('validation', `Check what you typed. ${NEEDS}`); }
      try {
        // The fresh proof binds the write to the cookie used here. A cookie
        // switch before /me is detected below; a later switch fails server CSRF.
        await bootstrap();
        await confirmOwner(expectedOwnerId);
        await send(request.path, request.method, request.body);
        if (action.kind !== 'revoke') return { signedOut: true };
        // The list's current flag can be stale after same-owner cookie rotation.
        // Ask the server whether this browser still has the expected identity.
        try {
          await confirmOwner(expectedOwnerId);
          return { signedOut: false };
        } catch (error) {
          if (error instanceof AuthError && error.kind === 'session-expired') return { signedOut: true };
          throw error;
        }
      }
      finally { csrfToken = null; }
    },
    tracker: createTracker(trackerSend),
    login: (input: Credentials) => credentialsAction('login', input),
    register: (input: Credentials) => credentialsAction('register', input),
    logout: async () => { await bootstrap(); try { await send('/api/browser/auth/logout', 'POST', {}); } finally { csrfToken = null; } },
  };
}
