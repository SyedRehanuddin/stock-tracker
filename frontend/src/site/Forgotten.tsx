import { useState, type FormEvent, type ReactNode } from 'react';
import { useAuth } from '../app/auth';
import { AuthError } from '../lib/browser-auth';
import { createForgottenPassword, type Sent } from '../lib/forgotten-password';
import { Header } from './Frame';
import { Field, Notice } from './parts';

const passwords = createForgottenPassword();
const reason = (failure: unknown) => failure instanceof AuthError ? failure.message : 'That did not work. Try again.';

function Door({ title, words, tone = 'wait', children }: { title: string; words: string; tone?: 'wait' | 'buy'; children: ReactNode }) {
  return <Field tone={tone} as="div" className="door"><Header />
    <main id="main" className="door-main"><div className="door-words"><h1 tabIndex={-1} className="headline">{title}</h1><p>{words}</p></div>{children}</main></Field>;
}

/** Ask for a link. The answer is the same whether or not the address has an account. */
export function Forgot() {
  const [email, setEmail] = useState(''), [busy, setBusy] = useState(false), [problem, setProblem] = useState(''), [sent, setSent] = useState<Sent | null>(null);
  const insecure = window.location.protocol !== 'https:';
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || insecure) return;
    setProblem(''); setBusy(true);
    try { setSent(await passwords.ask(email)); } catch (failure) { setProblem(reason(failure)); } finally { setBusy(false); }
  }
  if (sent) return <Door title="Look for the link." words={`It works once, for ${sent.minutes} minutes.`}>
    <section className="door-form" aria-label="Link sent"><div role="status" className="door-sent"><p>If <b>{email.trim()}</b> has an account here, a link is on its way.</p>
      {sent.email && <p><b>Email.</b> Not there after a few minutes? Look in Spam.</p>}
      {sent.telegram && <p><b>Telegram.</b> {sent.email ? 'If you connected it, the link is there too.' : 'This site cannot send email yet, so the link only comes to Telegram, if you connected it.'}</p>}</div>
      <button type="button" className="button button-line" onClick={() => setSent(null)}>Send it again</button>
      <p><a href="#/login">Back to sign in</a></p></section></Door>;
  return <Door title="Forgot it?" words="It happens. We send you a link, and you choose a new password.">
    <form className="door-form" onSubmit={event => void submit(event)} aria-busy={busy} aria-label="Forgot password">
      {insecure && <Notice>Accounts need the secure address, which starts with https.</Notice>}
      <label>Email of your account<input type="email" required autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={254} value={email} onChange={event => setEmail(event.target.value)} /></label>
      <button className="button" disabled={busy || insecure}>{busy ? 'One moment…' : 'Send me a link'}</button>
      {problem && <Notice tone="error">{problem}</Notice>}
      <p>Remembered it? <a href="#/login">Sign in</a>.</p>
    </form></Door>;
}

/** Opened from the link. Opening it changes nothing, so mail scanners cannot use it up. */
export function ChoosePassword({ code }: { code: string }) {
  const auth = useAuth(), [password, setPassword] = useState(''), [shown, setShown] = useState(false), [busy, setBusy] = useState(false), [problem, setProblem] = useState(''), [ended, setEnded] = useState(false);
  const insecure = window.location.protocol !== 'https:', length = Array.from(password).length;
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || insecure) return;
    setProblem(''); setBusy(true);
    try {
      await passwords.choose(code, password);
      await auth.recoveryCompleted();
      window.location.replace('#/login');
    } catch (failure) {
      if (failure instanceof AuthError && failure.kind === 'not-found') setEnded(true); else setProblem(reason(failure));
      setBusy(false);
    }
  }
  if (ended) return <Door title="This link has ended." words="A link works once and only for a short time."><section className="door-form" aria-label="Link ended"><p role="alert">Ask for a new one. It takes a few seconds.</p><a className="button" href="#/forgot">Send me a new link</a><p><a href="#/login">Back to sign in</a></p></section></Door>;
  return <Door title="New password." words="Every browser is signed out when you save it. Then sign in with the new one." tone="buy">
    <form className="door-form" onSubmit={event => void submit(event)} aria-busy={busy} aria-label="New password">
      {insecure && <Notice>Accounts need the secure address, which starts with https.</Notice>}
      <label>New password<span className="secret"><input aria-label="New password" type={shown ? 'text' : 'password'} required autoComplete="new-password" maxLength={256} value={password} onChange={event => { setPassword(event.target.value); setProblem(''); }} aria-describedby="password-help" /><button type="button" className="text-button" aria-pressed={shown} onClick={() => setShown(old => !old)}>{shown ? 'Hide' : 'Show'}</button></span></label>
      <p id="password-help" className="small">{length === 0 ? 'At least 15 characters. A short sentence is easy to remember.' : length < 15 ? `${15 - length} more ${length === 14 ? 'character' : 'characters'} to go.` : 'Long enough.'}</p>
      <button className="button" disabled={busy || insecure}>{busy ? 'One moment…' : 'Save new password'}</button>
      {problem && <Notice tone="error">{problem}</Notice>}
    </form></Door>;
}

/** Opened from an email about price alerts. Opening it changes nothing, so mail scanners cannot answer for anyone. */
export function AlertEmails({ action, code }: { action: 'confirm' | 'stop'; code: string }) {
  const [busy, setBusy] = useState(false), [problem, setProblem] = useState(''), [state, setState] = useState<'asking' | 'done' | 'ended'>('asking');
  const insecure = window.location.protocol !== 'https:', starting = action === 'confirm';
  async function answer() {
    setProblem(''); setBusy(true);
    try { await passwords.alerts(action, code); setState('done'); }
    catch (failure) { if (failure instanceof AuthError && failure.kind === 'not-found') setState('ended'); else setProblem(reason(failure)); }
    finally { setBusy(false); }
  }
  if (state === 'ended') return <Door title="This link has ended." words="You can turn emails on or off in Settings."><section className="door-form" aria-label="Link ended"><a className="button" href="#/settings">Open Settings</a></section></Door>;
  if (state === 'done') return <Door title={starting ? 'Emails are on.' : 'Emails are off.'} words={starting ? 'You get an email when a product reaches your target or is back in stock.' : 'No more price alerts come to this address.'} tone={starting ? 'buy' : 'wait'}>
    <section className="door-form" aria-label="Saved"><p role="status">{starting ? 'If the first one lands in Spam, mark it as “not spam”.' : 'Telegram messages do not change. You can turn emails on again in Settings.'}</p><a className="button" href="#/products">Go to my products</a></section></Door>;
  return <Door title={starting ? 'Price alerts here?' : 'Stop the emails?'} words={starting ? 'We email this address when a product you watch reaches your target or is back in stock.' : 'You stop getting price alerts by email. Emails about your password still come.'} tone={starting ? 'buy' : 'wait'}>
    <section className="door-form" aria-label="Price alerts by email">{insecure && <Notice>Accounts need the secure address, which starts with https.</Notice>}
      <button className="button" disabled={busy || insecure} onClick={() => void answer()}>{busy ? 'One moment…' : starting ? 'Yes, email me' : 'Stop the emails'}</button>
      {problem && <Notice tone="error">{problem}</Notice>}
      {starting && <p>Did you not ask for this? Close this page and nothing happens.</p>}</section></Door>;
}
