import { AuthError, type AccountResponse, type createBrowserAuthClient, type Credentials } from './browser-auth';
import type { AccountSecurityAction } from './account-security';

export interface AuthSnapshot {
  status: 'checking' | 'anonymous' | 'authenticated' | 'unavailable';
  account: AccountResponse | null;
  busy: boolean;
  checking: boolean;
  needsCheck: boolean;
  notice: string;
  error: AuthError | null;
  retryAt: number;
}
export function createAuthSession(client: ReturnType<typeof createBrowserAuthClient>) {
  let state: AuthSnapshot = { status: 'checking', account: null, busy: false, checking: false, needsCheck: false, notice: '', error: null, retryAt: 0 };
  const listeners = new Set<() => void>();
  let generation = 0;
  let check: AbortController | null = null;
  let recognizedSession = false;
  const update = (next: Partial<AuthSnapshot>) => { state = { ...state, ...next }; listeners.forEach(listener => listener()); };
  const cancelCheck = () => { generation++; check?.abort(); check = null; };
  async function refresh() {
    if (state.busy || check) return;
    const controller = new AbortController(); check = controller;
    const current = ++generation;
    update({ checking: true });
    try {
      await client.bootstrap(controller.signal);
      const account = await client.me(controller.signal);
      if (current === generation) { recognizedSession = true; update({ status: 'authenticated', account, error: null, needsCheck: false }); }
    } catch (error) {
      if (current !== generation || controller.signal.aborted) return;
      const failure = error instanceof AuthError ? error : new AuthError('unavailable', 'The site didn’t answer. Try again in a moment.');
      if (failure.kind === 'session-expired') {
        update({ status: 'anonymous', account: null, error: null, needsCheck: false, ...(recognizedSession ? { notice: 'You have been signed out. Sign in again.' } : {}) });
        recognizedSession = false;
      }
      else update({ status: 'unavailable', account: null, error: failure, needsCheck: true });
    } finally {
      if (current === generation) { check = null; update({ checking: false }); }
    }
  }
  async function action(kind: 'login' | 'register' | 'logout', credentials?: Credentials): Promise<boolean> {
    if (state.busy || state.needsCheck || state.retryAt > Date.now()) return false;
    cancelCheck();
    const current = generation;
    update({ busy: true, checking: false, notice: '', error: null });
    try {
      if (kind === 'login') {
        const account = await client.login(credentials!);
        if (current !== generation) return false;
        recognizedSession = true;
        update({ status: 'authenticated', account, notice: 'Signed in.' });
      } else if (kind === 'register') {
        await client.register(credentials!);
        if (current !== generation) return false;
        // The same sign-in as from the form: its own proof, its own limits and a new session.
        const account = await client.login(credentials!).catch(() => null);
        if (current !== generation) return false;
        recognizedSession = account !== null;
        update(account ? { status: 'authenticated', account, notice: 'Signed in.' } : { status: 'anonymous', account: null, notice: 'Your account is ready. Now sign in.' });
      } else {
        await client.logout();
        if (current !== generation) return false;
        recognizedSession = false;
        update({ status: 'anonymous', account: null, notice: 'You have signed out.' });
      }
      // Rotation changes the proof's binding. A failed read never replays an action.
      try { await client.bootstrap(); }
      catch (error) {
        if (current !== generation) return false;
        update({ status: 'unavailable', account: null, needsCheck: true, error: error instanceof AuthError ? error : new AuthError('unavailable', 'The site didn’t answer. Reload the page and try again.') });
      }
      return current === generation;
    } catch (error) {
      if (current !== generation) return false;
      const failure = error instanceof AuthError ? error : new AuthError('uncertain', 'No answer came back, so this may or may not have worked. Reload the page to see.');
      const needsCheck = ['uncertain', 'csrf', 'invalid-response', 'unavailable', 'https-required'].includes(failure.kind);
      update({ status: needsCheck ? 'unavailable' : 'anonymous', account: null, error: failure, needsCheck, retryAt: failure.retryAfterSeconds ? Date.now() + failure.retryAfterSeconds * 1000 : state.retryAt, ...(failure.kind === 'session-expired' ? { notice: failure.message } : {}) });
      return false;
    } finally { update({ busy: false }); }
  }
  async function securityAction(input: AccountSecurityAction): Promise<boolean> {
    if (state.busy || state.needsCheck || state.retryAt > Date.now() || state.status !== 'authenticated' || !state.account) return false;
    cancelCheck();
    const current = generation;
    const owner = state.account.id;
    update({ busy: true, checking: false, notice: '', error: null });
    try {
      const receipt = await client.securityAction(input, owner);
      if (current !== generation || state.account?.id !== owner) return false;
      const signsOut = receipt.signedOut;
      if (signsOut) {
        recognizedSession = false;
        const notice = input.kind === 'change-password' ? 'Password changed, and every browser is signed out. Sign in with your new password.' : input.kind === 'delete-account' ? 'Your account and everything in it are deleted.' : input.kind === 'logout-all' ? 'Every browser is signed out, this one too. Telegram is disconnected.' : 'You are signed out here.';
        update({ status: 'anonymous', account: null, needsCheck: false, notice });
      } else update({ notice: 'That browser is signed out.' });
      return true;
    } catch (error) {
      if (current !== generation || state.account?.id !== owner) return false;
      const failure = error instanceof AuthError ? error : new AuthError('uncertain', 'No answer came back, so this may or may not have worked. Reload the page to see.');
      const retained = ['reauthentication', 'rate-limited', 'validation', 'conflict', 'not-found', 'blocked'].includes(failure.kind);
      if (!retained) {
        recognizedSession = false;
        update({ status: failure.kind === 'session-expired' ? 'anonymous' : 'unavailable', account: null, needsCheck: failure.kind !== 'session-expired' });
      }
      update({ error: failure, retryAt: failure.retryAfterSeconds ? Date.now() + failure.retryAfterSeconds * 1000 : state.retryAt });
      return false;
    } finally { update({ busy: false }); }
  }
  return {
    getSnapshot: () => state,
    subscribe: (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; },
    refresh, cancelCheck, securityAction,
    recoveryCompleted: async (telegramDisconnected = false) => {
      cancelCheck();
      recognizedSession = false;
      update({ status: 'anonymous', account: null, busy: false, checking: false, needsCheck: false, error: null, retryAt: 0, notice: 'Password saved, and every browser is signed out. Sign in with your new password.' + (telegramDisconnected ? ' Telegram was disconnected too. You can connect it again in Settings.' : '') });
      await refresh();
    },
    accountSecurity: {
      sessions: async (cursor?: string | null, signal?: AbortSignal) => {
        if (state.status !== 'authenticated' || !state.account || state.busy || state.needsCheck) throw new AuthError('canceled', 'Confirm your session before loading account history.');
        const owner = state.account.id;
        const current = generation;
        try {
          const page = await client.accountSecurity.sessions(owner, cursor, signal);
          if (current !== generation || state.account?.id !== owner || state.needsCheck || signal?.aborted) throw new AuthError('canceled', 'The session list request was canceled.');
          return page;
        } catch (error) {
          if (current === generation && state.account?.id === owner && error instanceof AuthError && ['csrf', 'session-expired'].includes(error.kind)) {
            cancelCheck();
            recognizedSession = false;
            update({ status: error.kind === 'session-expired' ? 'anonymous' : 'unavailable', account: null, checking: false, needsCheck: error.kind !== 'session-expired', error });
          }
          throw error;
        }
      },
    },
    sessionChanged: () => {
      // A cross-tab notice invalidates both identity and any older /me response.
      // If a mutation is in flight, needsCheck keeps owner reads blocked afterward.
      cancelCheck();
      update({ status: state.busy ? 'unavailable' : 'checking', account: null, checking: false, needsCheck: true, error: null });
      return refresh();
    },
    rejectRead: (owner: string, error: AuthError) => {
      if (state.account?.id !== owner || state.busy || !['session-expired', 'csrf'].includes(error.kind)) return;
      cancelCheck();
      recognizedSession = false;
      if (error.kind === 'session-expired') update({ status: 'anonymous', account: null, checking: false, error: null, needsCheck: false, notice: 'You have been signed out. Sign in again.' });
      else update({ status: 'unavailable', account: null, checking: false, error, needsCheck: true });
    },
    login: (input: Credentials) => action('login', input),
    register: (input: Credentials) => action('register', input),
    logout: () => action('logout'),
  };
}
