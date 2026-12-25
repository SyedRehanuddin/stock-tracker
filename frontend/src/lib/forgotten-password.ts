import { AuthError, validateCredentials } from './browser-auth';

/** What the site can use to send a link. It says nothing about the account. */
export interface Sent { email: boolean; telegram: boolean; minutes: number; /** Many links were asked for from this internet connection today, so one may not come. */ crowded: boolean }

const offline = () => new AuthError('unavailable', 'The site didn’t answer. It can take a minute to wake up. Try again.');

export function createForgottenPassword(transport: typeof fetch = (...request) => fetch(...request)) {
  async function send(path: string, options: RequestInit) {
    try {
      return await transport('/api/browser/auth/' + path, { credentials: 'same-origin', cache: 'no-store', redirect: 'error', referrerPolicy: 'same-origin', signal: AbortSignal.timeout(60_000), ...options });
    } catch { throw offline(); }
  }
  async function post(path: string, body: Record<string, string>) {
    const ask = () => send('csrf', { headers: { Accept: 'application/json', 'X-StockTracker-CSRF': 'bootstrap' } });
    let proof = await ask();
    if (proof.status === 401) proof = await ask(); // An old sign-in had ended. The first answer cleared it.
    const token = proof.ok ? (await proof.json().catch(() => null) as { csrf_token?: unknown } | null)?.csrf_token : null;
    if (typeof token !== 'string') throw offline();
    const response = await send(path, { method: 'POST', headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRF-Token': token }, body: JSON.stringify(body) });
    if (response.ok) return response;
    if (response.status === 429) {
      const minutes = Math.max(1, Math.ceil(Number(response.headers.get('Retry-After') ?? 900) / 60)) || 15;
      throw new AuthError('rate-limited', `Too many tries. Wait ${minutes} ${minutes === 1 ? 'minute' : 'minutes'}, then try again.`);
    }
    if (response.status === 400) throw new AuthError('not-found', 'This link has expired or was already used.');
    if (response.status === 422) throw new AuthError('validation', 'Check what you typed and try again.');
    if (response.status === 503 && path.endsWith('forgot')) throw new AuthError('unavailable', 'The site can’t send links right now. Try again later.');
    throw offline();
  }
  return {
    async ask(email: string): Promise<Sent> {
      const response = await post('password/forgot', { email: validateCredentials({ email, password: 'only the email is checked' }, false).email });
      const body = await response.json().catch(() => null) as Partial<Sent> | null;
      return { email: body?.email === true, telegram: body?.telegram === true, minutes: Number(body?.minutes) || 30, crowded: body?.crowded === true };
    },
    /** Answers whether Telegram was disconnected too. */
    async choose(code: string, password: string): Promise<boolean> {
      try { validateCredentials({ email: 'someone@example.com', password }, true); } catch { throw new AuthError('validation', 'The new password needs 15 to 128 characters.'); }
      const response = await post('password/reset', { code, new_password: password });
      return (await response.json().catch(() => null) as { telegram_disconnected?: unknown } | null)?.telegram_disconnected === true;
    },
    /** The links in emails about price alerts. They work without signing in. */
    async alerts(action: 'confirm' | 'stop', code: string): Promise<void> { await post('email/' + action, { code }); },
  };
}
