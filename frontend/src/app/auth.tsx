import { createContext, useContext, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { createBrowserAuthClient, type AuthError, type Credentials } from '../lib/browser-auth';
import { createAuthSession, type AuthSnapshot } from '../lib/auth-session';
import type { Tracker } from '../lib/tracker';
import type { AccountSecurityAction } from '../lib/account-security';

interface AuthContextValue extends AuthSnapshot {
  login: (credentials: Credentials) => Promise<boolean>;
  register: (credentials: Credentials) => Promise<boolean>;
  logout: () => Promise<boolean>;
  refresh: () => Promise<void>;
  rejectRead: (owner: string, error: AuthError) => void;
  tracker: Tracker;
  accountSecurity: ReturnType<typeof createAuthSession>['accountSecurity'];
  securityAction: (action: AccountSecurityAction) => Promise<boolean>;
  recoveryCompleted: (telegramDisconnected?: boolean) => Promise<void>;
}
const AuthContext = createContext<AuthContextValue | null>(null);
export function AuthProvider({ children }: { children: ReactNode }) {
  const [services] = useState(() => {
    const client = createBrowserAuthClient();
    const session = createAuthSession(client);
    return { session, accountSecurity: session.accountSecurity, tracker: client.tracker };
  });
  const { session } = services;
  const state = useSyncExternalStore(session.subscribe, session.getSnapshot);
  const channel = useRef<BroadcastChannel | null>(null);
  useEffect(() => {
    void session.refresh();
    const refresh = () => { if (document.visibilityState === 'visible' && !session.getSnapshot().needsCheck) void session.refresh(); };
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    const timer = window.setInterval(() => { if (session.getSnapshot().status === 'authenticated') refresh(); }, 30000);
    try {
      if ('BroadcastChannel' in window) {
        channel.current = new BroadcastChannel('stocktracker-session-notices');
        channel.current.onmessage = event => { if (event.data === 'session-changed') void session.sessionChanged(); };
      }
    } catch { /* Focus and periodic checks remain available when channels are disabled. */ }
    return () => {
      session.cancelCheck();
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', refresh);
      window.clearInterval(timer);
      channel.current?.close(); channel.current = null;
    };
  }, [session]);
  const announce = async (action: Promise<boolean>) => {
    const success = await action;
    if (success) { try { channel.current?.postMessage('session-changed'); } catch { /* No secrets or identity are transferred. */ } }
    return success;
  };
  const recoveryCompleted = async (telegramDisconnected?: boolean) => {
    // The server cleared its cookies. Drop cached owner state and notify other tabs.
    try { channel.current?.postMessage('session-changed'); } catch { /* The local refresh remains available. */ }
    await session.recoveryCompleted(telegramDisconnected);
  };
  return <AuthContext value={{ ...state, recoveryCompleted, accountSecurity: services.accountSecurity, securityAction: action => announce(session.securityAction(action)), tracker: services.tracker, refresh: session.refresh, rejectRead: session.rejectRead, login: credentials => announce(session.login(credentials)), register: credentials => announce(session.register(credentials)), logout: () => announce(session.logout()) }}>{children}</AuthContext>;
}
export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error('Account context is missing.');
  return value;
}
