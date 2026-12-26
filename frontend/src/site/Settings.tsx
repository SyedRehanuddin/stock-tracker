import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { useAuth } from '../app/auth';
import { useTheme, type ThemePreference } from '../app/theme';
import { accountSecurityRequest, LEAST, type AccountSecurityAction, type AccountSession } from '../lib/account-security';
import { NEEDS } from '../lib/browser-auth';
import { moment } from './answer';
import { Choices } from './Choices';
import { Email } from './Email';
import { PlainPage } from './Frame';
import { Notice } from './parts';
import { message, useStore } from './source';
import { Telegram } from './Telegram';

function Sessions() {
  const { accountSecurity, securityAction, busy, checking } = useAuth();
  const [active, setActive] = useState<AccountSession[] | null>(null), [error, setError] = useState(''), [round, setRound] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    accountSecurity.sessions(null, controller.signal).then(page => { setActive(page.items.filter(item => item.status === 'ACTIVE')); setError(''); }).catch((failure: unknown) => { if (!controller.signal.aborted) setError(message(failure)); });
    return () => controller.abort();
  }, [accountSecurity, round]);
  if (error) return <><Notice tone="error">{error}</Notice><button className="button button-line" onClick={() => setRound(n => n + 1)}>Try again</button></>;
  if (!active) return <p role="status">Loading…</p>;
  return <ul className="sessions">{active.map(session => <li key={session.id}><span><strong>{session.current ? 'This browser' : 'Another browser'}</strong>Signed in {moment(session.created_at)}</span>{!session.current && <button className="text-button" disabled={busy || checking} onClick={() => void securityAction({ kind: 'revoke', sessionId: session.id, current: false }).then(ok => { if (ok) setRound(n => n + 1); })}>Sign it out</button>}</li>)}</ul>;
}
/** One form for the three actions that need the password again. */
function Confirmed({ title, warning, button, kind }: { title: string; warning: string; button: string; kind: 'change-password' | 'logout-all' | 'delete-account' }) {
  const auth = useAuth(), [error, setError] = useState('');
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget, values = new FormData(form), current_password = String(values.get('current') ?? '');
    const next = String(values.get('next') ?? '');
    form.reset(); setError('');
    if (kind === 'change-password' && next !== values.get('again')) { setError('The two new passwords don’t match. Type them again.'); return; }
    if (kind === 'delete-account' && values.get('word') !== 'DELETE') { setError('Type DELETE in capital letters to go on.'); return; }
    const action: AccountSecurityAction = kind === 'change-password' ? { kind, current_password, new_password: next } : kind === 'delete-account' ? { kind, current_password, confirmation: 'DELETE' } : { kind, current_password };
    try { accountSecurityRequest(action); } catch { setError(kind === 'change-password' ? `${NEEDS} It must be different from the old one.` : 'Type your current password.'); return; }
    if (!await auth.securityAction(action)) setError('That didn’t work. Check your current password and try again.');
  }
  return <details className={'guarded' + (kind === 'delete-account' ? ' guarded-end' : '')}><summary>{title}</summary><form onSubmit={event => void submit(event)}><p>{warning}</p>
    <label>Current password<input name="current" type="password" autoComplete="current-password" required maxLength={256} /></label>
    {kind === 'change-password' && <><label>New password, at least {LEAST} characters<input name="next" type="password" autoComplete="new-password" required maxLength={256} /></label><label>New password again<input name="again" type="password" autoComplete="new-password" required maxLength={256} /></label></>}
    {kind === 'delete-account' && <label>Type DELETE<input name="word" autoComplete="off" required maxLength={6} /></label>}
    <button className="button" disabled={auth.busy || auth.checking}>{auth.busy ? 'Working…' : button}</button>{error && <Notice tone="error">{auth.error?.message ?? error}</Notice>}</form></details>;
}
const Row = ({ title, children }: { title: string; children: ReactNode }) => <section className="setting"><h2>{title}</h2><div>{children}</div></section>;
export function Settings() {
  const auth = useAuth(), { preference, setPreference } = useTheme(), { list } = useStore();
  const looks: [ThemePreference, string][] = [['light', 'Light'], ['dark', 'Dark'], ['system', 'Same as this device']];
  return <PlainPage current="settings"><div className="plain-head"><h1 tabIndex={-1} className="headline">Settings</h1>
      <div className="signed"><p>Signed in as <strong className="email">{auth.account?.email}</strong></p><button className="button button-line" disabled={auth.busy} onClick={() => void auth.logout()}>Sign out</button></div></div>
    <Row title="Telegram"><Telegram /></Row>
    <Row title="Email"><Email /></Row>
    <Row title="Extra alerts"><Choices /></Row>
    <Row title="Appearance"><div className="choices" role="group" aria-label="Appearance">{looks.map(([value, name]) => <button key={value} type="button" aria-pressed={preference === value} onClick={() => setPreference(value)}>{name}</button>)}</div></Row>
    <Row title="Where you are signed in"><Sessions /><Confirmed kind="logout-all" title="Sign out everywhere" button="Sign out everywhere" warning={'This signs you out in every browser, this one too, and disconnects Telegram. You can connect it again after you sign in.' + (list?.telegram_linked && !list.email_alerts ? ' You have no email alerts, so until then products you added more than 7 days ago aren’t checked.' : '')} /></Row>
    <Row title="Security"><Confirmed kind="change-password" title="Change password" button="Change password" warning="This signs you out in every browser, this one too. Then sign in with the new password." /><Confirmed kind="delete-account" title="Delete my account" button="Delete my account" warning="This deletes your email address, password, products, targets, PIN codes, purchases, messages and Telegram connection. Links you shared stop working. You can’t undo this." /></Row>
  </PlainPage>;
}
