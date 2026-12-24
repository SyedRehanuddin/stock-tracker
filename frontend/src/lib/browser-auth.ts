import { createTracker, type TrackerSend } from './tracker';
import { trackerPathAllowed } from './tracker-paths';
import { amountUnits } from './tracking-contracts';
import { accountSecurityPathAllowed, accountSecurityRequest, accountSessionsPath, boundedAccountSecurityJson, sessionPageResponse, type AccountSecurityAction } from './account-security';
import { alertPath, alertPathAllowed, targetInput, preferencesResponse, decisionsResponse, receiptResponse, type PreferenceInput } from './alert-contracts';
import type { AccountResponse, AddEntry, AmazonEntry, CatalogItem, EntryResponse, LabelUpdate, TrackingPatch } from './contracts';
import { entryResponse, eventsResponse, historyResponse, isSubscriptionId, latestResponse, watchlistResponse } from './dashboard-contracts';
import { addWatchlistInput, amazonInputIdentity, amazonOnboardingInput, catalogIdentity, catalogResponse, normalizeWatchlistLabel, trackingSettingsResponse, trackingPatchInput } from './watchlist-contracts';
import { watchlistPathAllowed } from './watchlist-paths';
import { localTrackingOrigin, trackingPath, trackingPathAllowed, type EvidenceOrigin } from './tracking-paths';
import { historyResponse as trackingHistoryResponse, streamsResponse, summaryResponse, type TrackingScope } from './tracking-contracts';

export type AuthErrorKind = 'https-required' | 'blocked' | 'invalid-credentials' | 'session-expired' | 'csrf' | 'rate-limited' | 'duplicate' | 'validation' | 'unavailable' | 'uncertain' | 'invalid-response' | 'canceled' | 'not-found' | 'history-limit' | 'conflict' | 'reauthentication';
export class AuthError extends Error {
  override name = 'AuthError';
  readonly occurredAt = Date.now();
  constructor(public readonly kind: AuthErrorKind, message: string, public readonly retryAfterSeconds?: number) { super(message); }
}
export interface Credentials { email: string; password: string }
export function validateCredentials(input: Credentials, register: boolean): Credentials {
  const email = input.email.trim().toLowerCase();
  const [local, domain, extra] = email.split('@');
  if (extra !== undefined || email.length > 254 || !local || local.length > 64 || !/^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+$/.test(local) || local.startsWith('.') || local.endsWith('.') || local.includes('..') || !domain || !domain.includes('.') || !domain.split('.').every(part => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(part))) {
    throw new AuthError('validation', 'Enter a valid email address.');
  }
  const count = Array.from(input.password).length;
  if (count < (register ? 15 : 1) || count > 128 || Array.from(input.password).some(character => character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127) || /[\uD800-\uDFFF]/u.test(input.password) || (register && !input.password.trim())) {
    throw new AuthError('validation', register ? 'Use a password of 15–128 characters without control characters. Spaces are preserved.' : 'Enter your password (1–128 characters, without control characters).');
  }
  return { email, password: input.password };
}
const object = (value: unknown): value is Record<string, unknown> => value !== null && typeof value === 'object';
const invalid = () => new AuthError('invalid-response', 'The account service returned an unexpected response. Please check your session before another action.');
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
    if (!valid) throw new AuthError('https-required', 'HTTPS is required for account access. Open the trusted HTTPS address to sign in. The demo is still available.');
  }
  async function send(path: string, method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE', body?: Credentials | PreferenceInput | AddEntry | AmazonEntry | LabelUpdate | TrackingPatch | Record<string, string> | Record<string, never>, signal?: AbortSignal): Promise<unknown> {
    requireHttps();
    const allowed = method === 'GET' ? ['/api/browser/auth/csrf', '/api/auth/me', '/api/mock-catalog'] : method === 'POST' ? ['/api/browser/auth/login', '/api/browser/auth/register', '/api/browser/auth/logout'] : [];
    const dashboardRead = method === 'GET' && (path === '/api/watchlist' || /^\/api\/watchlist\/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\/(?:latest-check|(?:history|events)\?limit=6)$/i.test(path));
    const alertOperation = alertPathAllowed(method, path);
    const trackingRead = trackingPathAllowed(method, path) || alertOperation;
    const watchlistOperation = watchlistPathAllowed(method, path);
    const securityOperation = accountSecurityPathAllowed(method, path);
    if (!allowed.includes(path) && !dashboardRead && !trackingRead && !watchlistOperation && !securityOperation) throw new AuthError('blocked', 'This account API operation is not enabled.');
    if (trackingRead && !localTrackingOrigin(origin())) throw new AuthError('blocked', 'Tracking preview requires loopback HTTPS.');
    if (signal?.aborted) throw new AuthError('canceled', 'The account check was canceled.');
    const mutation = method !== 'GET';
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (path === '/api/browser/auth/csrf') headers['X-StockTracker-CSRF'] = 'bootstrap';
    if (mutation) {
      if (!csrfToken) throw new AuthError('csrf', 'Refresh account security before trying this action again.');
      headers['X-CSRF-Token'] = csrfToken;
      headers['Content-Type'] = 'application/json';
    }
    const timeout = AbortSignal.timeout(12000);
    const requestSignal = signal ? AbortSignal.any([signal, timeout]) : timeout;
    try {
      const response = await transport(path, { method, headers, credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy: 'same-origin', signal: requestSignal, ...(mutation ? { body: JSON.stringify(body ?? {}) } : {}) });
      if (!response.ok) {
        if (response.status === 401) { csrfToken = null; throw new AuthError(path === '/api/browser/auth/login' ? 'invalid-credentials' : 'session-expired', path === '/api/browser/auth/login' ? 'The email or password is incorrect.' : 'Your session has expired or was revoked. Sign in again.'); }
        if (response.status === 403) {
          csrfToken = null;
          if (securityOperation && method === 'POST' && response.headers.get('content-type')?.split(';')[0].trim().toLowerCase() === 'application/json') {
            try {
              const detail = await boundedAccountSecurityJson(response, 256);
              if (object(detail) && Object.keys(detail).length === 1 && detail.detail === 'Current password is incorrect.') throw new AuthError('reauthentication', 'Your current password is incorrect.');
            } catch (error) { if (error instanceof AuthError) throw error; }
          }
          throw new AuthError('csrf', 'The security check expired or was rejected. No automatic retry was made. Check your session, then try again deliberately.');
        }
        if (securityOperation && response.status === 404) throw new AuthError('not-found', 'This session is no longer accessible. Refresh the session list.');
        if (securityOperation && response.status === 409) throw new AuthError('conflict', 'The account change conflicts with current data. Choose a different new password or check your session.');
        if (securityOperation && [413, 422].includes(response.status)) throw new AuthError('validation', 'Check the account fields. New passwords need 15–128 characters without control characters.');
        if (watchlistOperation && path !== '/api/watchlist' && response.status === 404) throw new AuthError('not-found', 'This watchlist entry is not accessible to your account or has been removed. Reload your watchlist.');
        if (watchlistOperation && path.endsWith('/tracking') && response.status === 409) throw new AuthError('conflict', 'Tracking settings cannot be changed in the current state. Real monitoring stays dormant. Reload your watchlist before another change.');
        if (watchlistOperation && path.endsWith('/tracking') && [413,422].includes(response.status)) throw new AuthError('validation', 'Use a whole-number interval from 60 to 2,147,483,647 seconds and an explicit pause choice.');
        if (watchlistOperation && mutation && response.status === 409) throw new AuthError('conflict', 'The product may already be saved, your watchlist may be full, or the entry has linked records. Reload your watchlist before another change.');
        if (watchlistOperation && [413, 422].includes(response.status)) throw new AuthError('validation', 'Use a supported product, an Amazon.in ASIN or HTTPS product URL with a six-digit Indian PIN, and a label of at most 120 characters without control characters.');
        if (trackingRead && response.status === 404) throw new AuthError('not-found', 'This preview is disabled, or the saved context is not accessible to your account. No ownership details are disclosed.');
        if (alertOperation && mutation && response.status === 413) throw new AuthError('validation', 'The preference request exceeds its allowed size. Reload settings before trying again.');
        if (trackingRead && response.status === 413) throw new AuthError('history-limit', 'This history exceeds the supported 500-observation snapshot or 128-KiB response limit. No partial totals are shown.');
        if (trackingRead && response.status === 422) throw new AuthError('validation', 'This saved context or page request is not supported. Select the context again.');
        if (alertOperation && response.status === 409) throw new AuthError('conflict', 'The preference change conflicted with current data. Reload settings before trying again.');
        if (response.status === 409) throw new AuthError('duplicate', 'An account with that email already exists. Try signing in.');
        if (response.status === 422) throw new AuthError('validation', 'Check your email and password. Registration needs a password of 15–128 characters.');
        if (response.status === 429) {
          const raw = response.headers.get('Retry-After');
          const seconds = raw && /^\d+$/.test(raw) ? Number(raw) : raw ? Math.ceil((Date.parse(raw) - Date.now()) / 1000) : 60;
          const retry = Number.isFinite(seconds) ? Math.max(1, Math.min(86400, seconds)) : 60;
          throw new AuthError('rate-limited', `Too many attempts. Wait ${retry} seconds before trying again.`, retry);
        }
        throw new AuthError(mutation ? 'uncertain' : 'unavailable', mutation ? 'We could not confirm whether this action completed. Check your session before making a new attempt. It was not retried.' : 'The account service is unavailable. Check your connection and try checking your session again.');
      }
      if (securityOperation && mutation) {
        if (response.status !== 204) throw invalid();
        await requireEmptyAccountBody(response, requestSignal);
        return undefined;
      }
      if (response.status === 204 && (path === '/api/browser/auth/logout' || watchlistOperation && method === 'DELETE')) return undefined;
      if (response.status !== (path === '/api/browser/auth/register' || ['/api/watchlist', '/api/watchlist/amazon'].includes(path) && method === 'POST' ? 201 : 200) || response.headers.get('content-type')?.split(';')[0].trim().toLowerCase() !== 'application/json') throw invalid();
      if (securityOperation) {
        try { return await boundedAccountSecurityJson(response); } catch { throw invalid(); }
      }
      if (trackingRead || watchlistOperation || path === '/api/mock-catalog') return await boundedTrackingJson(response, !trackingRead);
      try { return await response.json(); } catch { throw invalid(); }
    } catch (error) {
      if (error instanceof AuthError) throw error;
      if (!mutation && signal?.aborted) throw new AuthError('canceled', 'The account check was canceled.');
      throw new AuthError(mutation ? 'uncertain' : 'unavailable', mutation ? 'We could not confirm whether this action completed. Check your session before making a new attempt. It was not retried.' : 'Could not reach the account service. Check your connection and try checking your session again.');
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
    // "Check now" waits for Amazon's page to be read, which can take more than a minute.
    const timeout = AbortSignal.timeout(path.endsWith('/check') ? 150_000 : 30_000);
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
    throw new AuthError('unavailable', detail ?? 'The server had a problem. Try again in a moment.');
  };
  async function request(path: string, signal?: AbortSignal): Promise<AccountResponse> {
    if (path !== '/api/auth/me') throw new AuthError('blocked', 'This account API operation is not enabled.');
    return accountResponse(await send(path, 'GET', undefined, signal));
  }
  async function confirmOwner(expectedOwnerId: string, signal?: AbortSignal): Promise<void> {
    if (typeof expectedOwnerId !== 'string' || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(expectedOwnerId)) throw new AuthError('csrf', 'Check your signed-in account before another account action.');
    let account: AccountResponse;
    try { account = await request('/api/auth/me', signal); }
    catch (error) {
      if (error instanceof AuthError && ['session-expired', 'canceled'].includes(error.kind)) throw error;
      throw new AuthError('csrf', 'Your signed-in account could not be confirmed. Check your session before another account action.');
    }
    if (signal?.aborted) throw new AuthError('canceled', 'The account identity check was canceled.');
    if (account.id !== expectedOwnerId) throw new AuthError('csrf', 'Your signed-in account changed. Check your session before another account action.');
  }
  async function credentialsAction(kind: 'login' | 'register', input: Credentials): Promise<AccountResponse> {
    const validated = validateCredentials(input, kind === 'register');
    await bootstrap();
    try { return accountResponse(await send('/api/browser/auth/' + kind, 'POST', validated)); }
    finally { csrfToken = null; }
  }
  async function ownerRead<T>(path: string, validate: (value: unknown) => T, signal?: AbortSignal): Promise<T> {
    const data = await send(path, 'GET', undefined, signal);
    if (signal?.aborted) throw new AuthError('canceled', 'The dashboard request was canceled.');
    try { return validate(data); }
    catch { throw new AuthError('invalid-response', 'The dashboard returned an unexpected response. No sample data was substituted. Try refreshing the dashboard.'); }
  }
  async function subscriptionRead<T>(id: string, suffix: string, validate: (value: unknown) => T, signal?: AbortSignal): Promise<T> {
    if (!isSubscriptionId(id)) throw new AuthError('blocked', 'A valid watchlist subscription is required.');
    return ownerRead('/api/watchlist/' + id + '/' + suffix, validate, signal);
  }
  async function trackingRead<T>(path: string, validate: (value: unknown) => T, signal?: AbortSignal): Promise<T> {
    const data = await send(path, 'GET', undefined, signal);
    if (signal?.aborted) throw new AuthError('canceled', 'Tracking read canceled.');
    try { return validate(data); } catch { throw new AuthError('invalid-response', 'Saved tracking evidence did not match its contract. No sample values were substituted.'); }
  }
  const watchlistValidation = () => new AuthError('validation', 'Choose a supported fictional catalog product and a label of at most 120 characters without control characters.');
  function subscriptionPath(id: string): string {
    if (!isSubscriptionId(id)) throw new AuthError('blocked', 'A valid owned subscription is required.');
    return '/api/watchlist/' + id;
  }
  async function watchlistMutation<T>(path: string, method: 'POST' | 'PATCH' | 'DELETE', body: AddEntry | AmazonEntry | LabelUpdate | TrackingPatch | Record<string, never>, validate: (value: unknown) => T, signal?: AbortSignal, expectedOwner?:string): Promise<T> {
    requireHttps();
    await bootstrap(signal);
    try {
      if(expectedOwner) await confirmOwner(expectedOwner,signal);
      const data = await send(path, method, body, signal);
      if (signal?.aborted) throw new Error('Canceled completion');
      if(expectedOwner) await confirmOwner(expectedOwner,signal);
      return validate(data);
    } catch (error) {
      if (error instanceof AuthError && error.kind !== 'invalid-response') throw error;
      throw new AuthError('uncertain', 'The action may have completed, but its response could not be confirmed. Reload your watchlist before another change. It was not retried.');
    } finally { csrfToken = null; }
  }
  return {
    bootstrap, request, me: (signal?: AbortSignal) => request('/api/auth/me', signal),
    accountSecurity: {
      sessions: async (expectedOwnerId: string, cursor?: string | null, signal?: AbortSignal) => {
        let path: string;
        try { path = accountSessionsPath(cursor); } catch { throw new AuthError('validation', 'Refresh the session list to request a supported page.'); }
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
      try { request = accountSecurityRequest(action); } catch { throw new AuthError('validation', 'Check the account fields. Password spaces are preserved; new passwords need 15–128 characters without control characters.'); }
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
    watchlist: (signal?: AbortSignal) => ownerRead('/api/watchlist', watchlistResponse, signal),
    latest: (id: string, signal?: AbortSignal) => subscriptionRead(id, 'latest-check', latestResponse, signal),
    history: (id: string, signal?: AbortSignal) => subscriptionRead(id, 'history?limit=6', historyResponse, signal),
    events: (id: string, signal?: AbortSignal) => subscriptionRead(id, 'events?limit=6', eventsResponse, signal),
    watchlistActions: {
      addAmazon: async (input: string, pin: string, label: string | null, signal?: AbortSignal) => {
        let body: AmazonEntry;
        try { body = amazonOnboardingInput(input, pin, label); } catch { throw new AuthError('validation', 'Enter a supported Amazon.in ASIN or HTTPS product URL and a six-digit Indian PIN.'); }
        return watchlistMutation('/api/watchlist/amazon', 'POST', body, value => {
          const saved = entryResponse(value);
          if (saved.product.simulated || saved.product.product_id !== amazonInputIdentity(body.input) ||
              saved.product.context.delivery_region !== 'PIN:' + body.pin || saved.label !== body.label) throw new Error('Mismatched Amazon receipt');
          return saved;
        }, signal);
      },
      catalog: (signal?: AbortSignal) => ownerRead('/api/mock-catalog', catalogResponse, signal),
      settings: async (id: string, signal?: AbortSignal) => ownerRead(subscriptionPath(id) + '/tracking', value => trackingSettingsResponse(value, id), signal),
      updateTracking: async (entry:EntryResponse & {tracking:import('./contracts').TrackingResponse},input:TrackingPatch,owner:string,signal?:AbortSignal) => {
        if(!entry.product.simulated) throw new AuthError('blocked','Real product monitoring stays dormant. Use the private workspace for supported preferences.');
        let patch:TrackingPatch,saved:import('./contracts').TrackingResponse;
        try { entryResponse(entry);saved=trackingSettingsResponse(entry.tracking,entry.subscription_id);patch=trackingPatchInput(input); }
        catch { throw new AuthError('validation','Use supported subscription settings and a whole-number interval of at least 60 seconds.'); }
        await confirmOwner(owner,signal);
        const path=subscriptionPath(entry.subscription_id)+'/tracking';
        const fresh=await ownerRead(path,value=>trackingSettingsResponse(value,entry.subscription_id),signal);
        if(fresh.paused!==saved.paused || fresh.interval_seconds!==saved.interval_seconds) throw new AuthError('conflict','Saved settings changed since this editor opened. Reload your watchlist before editing again.');
        return watchlistMutation(path,'PATCH',patch,value=>{
          const result=trackingSettingsResponse(value,entry.subscription_id);
          if(result.paused!==(patch.paused??fresh.paused) || result.interval_seconds!==(patch.interval_seconds??fresh.interval_seconds) || result.next_check_at!==fresh.next_check_at) throw new Error('Tracking receipt changed');
          return result;
        },signal,owner);
      },
      add: async (product: CatalogItem, label: string | null, signal?: AbortSignal) => {
        let body: Required<AddEntry>;
        try { body = addWatchlistInput(product, label); } catch { throw watchlistValidation(); }
        return watchlistMutation('/api/watchlist', 'POST', body, value => {
          const saved = entryResponse(value);
          if (catalogIdentity(saved.product) !== catalogIdentity(product) || saved.label !== body.label) throw new Error('Mismatched add receipt');
          return saved;
        }, signal);
      },
      rename: async (entry: EntryResponse, label: string | null, signal?: AbortSignal) => {
        const path = subscriptionPath(entry.subscription_id);
        let normalized: string | null;
        try { entryResponse(entry); normalized = normalizeWatchlistLabel(label); } catch { throw watchlistValidation(); }
        return watchlistMutation(path, 'PATCH', { label: normalized }, value => {
          const saved = entryResponse(value);
          if (saved.subscription_id !== entry.subscription_id || catalogIdentity(saved.product) !== catalogIdentity(entry.product) || saved.label !== normalized) throw new Error('Mismatched label receipt');
          return saved;
        }, signal);
      },
      remove: async (id: string, signal?: AbortSignal) => watchlistMutation(subscriptionPath(id), 'DELETE', {}, value => {
        if (value !== undefined) throw new Error('Deletion not confirmed');
      }, signal),
    },
    tracking: {
      preferences: (id: string, scope: TrackingScope, signal?: AbortSignal) => trackingRead(alertPath(id, scope, 'alert-preferences'), value => preferencesResponse(value, scope), signal),
      decisions: (id: string, scope: TrackingScope, through?: number, after = 0, signal?: AbortSignal) => trackingRead(alertPath(id, scope, 'alert-decisions', through, after), value => decisionsResponse(value, scope), signal),
      savePreferences: async (id: string, scope: TrackingScope, input: PreferenceInput, signal?: AbortSignal) => {
        const path = alertPath(id, scope, 'put');
        if (!localTrackingOrigin(origin())) throw new AuthError('blocked', 'Tracking preview requires loopback HTTPS.');
        let body: PreferenceInput;
        try { body = targetInput(input.target_price !== null, input.target_price?.amount ?? '', input.restock_enabled); } catch { throw new AuthError('validation', 'Use an exact INR amount with up to six decimal places.'); }
        if (input.target_price && input.target_price.currency !== 'INR') throw new AuthError('validation', 'Only INR targets are supported.');
        await bootstrap(signal);
        try {
          const data = await send(path, 'PUT', body, signal);
          const receipt = receiptResponse(data, id, scope);
          if (receipt.restock_enabled !== body.restock_enabled || (receipt.target_price === null) !== (body.target_price === null) || receipt.target_price && body.target_price && amountUnits(receipt.target_price.amount) !== amountUnits(body.target_price.amount)) throw new AuthError('uncertain', 'The save response did not confirm your requested settings. Reload preferences before another change.');
          if (signal?.aborted) throw new AuthError('uncertain', 'The save may have completed. Reload preferences before another change.');
          return receipt;
        } catch (error) {
          if (error instanceof AuthError) throw error;
          throw new AuthError('uncertain', 'The save response could not be validated. Reload preferences before another change.');
        } finally { csrfToken = null; }
      },
      streams: (id: string, origin: EvidenceOrigin, cursor: string | null, signal?: AbortSignal) => trackingRead(trackingPath(id, 'streams', origin, undefined, { cursor }), value => streamsResponse(value, origin), signal),
      summary: (id: string, scope: TrackingScope, signal?: AbortSignal) => trackingRead(trackingPath(id, 'summary', scope.origin, scope.stream_id), value => summaryResponse(value, scope), signal),
      history: (id: string, scope: TrackingScope, through: number, after = 0, signal?: AbortSignal) => trackingRead(trackingPath(id, 'price-history', scope.origin, scope.stream_id, { through, after }), value => trackingHistoryResponse(value, scope), signal),
    },
    tracker: createTracker(trackerSend),
    login: (input: Credentials) => credentialsAction('login', input),
    register: (input: Credentials) => credentialsAction('register', input),
    logout: async () => { await bootstrap(); try { await send('/api/browser/auth/logout', 'POST', {}); } finally { csrfToken = null; } },
  };
}

export async function boundedTrackingJson(response: Response, watchlist = false): Promise<unknown> {
  const max = 128 * 1024, length = response.headers.get('content-length');
  const oversized = () => watchlist ? new AuthError('invalid-response', 'The watchlist response exceeds the 128-KiB limit. No partial collection is shown.') : new AuthError('history-limit', 'The saved-evidence response exceeds the 128-KiB limit. No partial data is displayed.');
  if (length !== null && (!/^\d+$/.test(length) || Number(length) > max)) { await response.body?.cancel(); throw oversized(); }
  if (!response.body) throw invalid();
  const reader = response.body.getReader(), chunks: Uint8Array[] = [];
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read(); if (done) break;
      size += value.byteLength;
      if (size > max) { await reader.cancel(); throw oversized(); }
      chunks.push(value);
    }
    const bytes = new Uint8Array(size); let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
    try { return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)); } catch { throw invalid(); }
  } finally { reader.releaseLock(); }
}
