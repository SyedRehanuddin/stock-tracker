import { useState, type FormEvent } from 'react';
import { useAuth } from '../app/auth';
import { AuthError } from '../lib/browser-auth';
import { createForgottenPassword, type Sent } from '../lib/forgotten-password';
import { inr } from './answer';
import { demoProducts } from './demo-data';
import { Scene } from './Frame';
import { Notice, Photo } from './parts';

const passwords = createForgottenPassword();
const reason = (failure: unknown) => failure instanceof AuthError ? failure.message : 'That didn’t work. Try again.';

const Insecure = () => window.location.protocol === 'https:' ? null : <Notice>Accounts need the secure address, which starts with https.</Notice>;

/** What an alert email looks like, so nobody has to guess what they say yes to. */
function ExampleEmail() {
  const product = demoProducts.find(item => item.id === 'lego')!;
  return <figure className="mail"><figcaption>An example of the email</figcaption><div className="mail-paper"><p className="mail-bar"><img src="/touch-icon.png" alt="" />BuyYet</p><div className="mail-top"><p className="mail-title">Buy it.</p><p>{product.name}</p></div><div className="mail-photo"><Photo product={product} morph={false} /></div><p className="mail-price">Price: <b>{inr(product.price!)}</b></p><p>{inr(product.target! - product.price!)} below your target of {inr(product.target!)}</p><span className="mail-button">Open on Amazon</span></div></figure>;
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
  if (sent) return <Scene title={sent.email ? 'Check your email.' : 'Check Telegram.'} words={`The link works once, for ${sent.minutes} minutes.`} beside={<section className="door-form" aria-label="Link sent"><div role="status" className="door-sent"><p>If <b>{email.trim()}</b> has an account here, a link is on its way.</p>
      {sent.email && <p><b>Email.</b> If it isn’t there after a few minutes, look in Spam.</p>}
      {sent.telegram && <p><b>Telegram.</b> {sent.email ? 'If you connected it, look there too.' : 'Emails can’t be sent right now, so the link only goes to Telegram, if you connected it.'}</p>}
      {sent.crowded && <p>Many links were asked for from your internet connection today. If none comes, try again tomorrow or from another connection, such as mobile data.</p>}</div>
      <button type="button" className="button button-line" onClick={() => setSent(null)}>Send it again</button>
      <p><a href="#/login">Back to sign in</a></p></section>} />;
  return <Scene title="Forgot your password?" words="Type your email, and we’ll send you a link to choose a new one." beside={<form className="door-form" onSubmit={event => void submit(event)} aria-busy={busy} aria-label="Forgot password">
      <Insecure />
      <label>Your account’s email<input type="email" required autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={254} value={email} onChange={event => setEmail(event.target.value)} /></label>
      <button className="button" disabled={busy || insecure}>{busy ? 'One moment…' : 'Send me a link'}</button>
      {problem && <Notice tone="error">{problem}</Notice>}
      <p>Remembered it? <a href="#/login">Sign in</a>.</p>
    </form>} />;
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
      await auth.recoveryCompleted(await passwords.choose(code, password));
      window.location.replace('#/login');
    } catch (failure) {
      if (failure instanceof AuthError && failure.kind === 'not-found') setEnded(true); else setProblem(reason(failure));
      setBusy(false);
    }
  }
  if (ended) return <Scene title="This link has expired." words={<span role="alert">Each link works once, and only for a short time. A new one takes a few seconds.</span>} tone="none" line="cut"><div className="actions"><a className="button" href="#/forgot">Send me a new link</a><a className="button button-line" href="#/login">Back to sign in</a></div></Scene>;
  return <Scene title="Choose a new password." words="Saving it signs you out in every browser. Then sign in with the new one." beside={<form className="door-form" onSubmit={event => void submit(event)} aria-busy={busy} aria-label="New password">
      <Insecure />
      <label>New password<span className="secret"><input aria-label="New password" type={shown ? 'text' : 'password'} required autoComplete="new-password" maxLength={256} value={password} onChange={event => { setPassword(event.target.value); setProblem(''); }} aria-describedby="password-help" /><button type="button" className="text-button" aria-pressed={shown} onClick={() => setShown(old => !old)}>{shown ? 'Hide' : 'Show'}</button></span></label>
      <p id="password-help" className="small">{length === 0 ? 'At least 15 characters. A short sentence is easy to remember.' : length < 15 ? `${15 - length} more ${length === 14 ? 'character' : 'characters'} to go.` : 'Long enough.'}</p>
      <button className="button" disabled={busy || insecure}>{busy ? 'One moment…' : 'Save new password'}</button>
      {problem && <Notice tone="error">{problem}</Notice>}
    </form>} />;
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
  if (state === 'ended') return <Scene title="This link no longer works." words="You can still turn emails on or off in Settings." tone="none" line="cut"><div className="actions"><a className="button" href="#/settings">Open Settings</a></div></Scene>;
  if (state === 'done') return starting
    ? <Scene title="Emails are on." words={<span role="status">You get an email when a product reaches your target or is back in stock. If the first one lands in Spam, mark it as “not spam”.</span>} tone="buy" line="done" beside={<ExampleEmail />}><div className="actions"><a className="button" href="#/products">Go to my products</a></div></Scene>
    : <Scene title="Emails are off." words={<span role="status">No more price alerts will come to this address. Telegram stays as it is. You can turn emails on again in Settings.</span>} tone="none" line="done"><div className="actions"><a className="button" href="#/products">Go to my products</a></div></Scene>;
  return <Scene title={starting ? 'Price alerts by email?' : 'Stop the emails?'} words={starting ? 'We’ll email this address when a product you watch reaches your target or is back in stock.' : 'Press the button, and no more price alerts will come to this address.'}
    beside={starting ? <ExampleEmail /> : <dl className="stays"><div><dt>This stops</dt><dd>Price alerts by email</dd><dd>The weekly summary by email</dd></div><div><dt>This stays</dt><dd>Messages on Telegram</dd><dd>Emails about your password</dd><dd>Your products and targets</dd></div></dl>}>
    <Insecure /><div className="actions"><button className="button" disabled={busy || insecure} onClick={() => void answer()}>{busy ? 'One moment…' : starting ? 'Yes, email me' : 'Stop the emails'}</button>{!starting && <a className="button button-line" href="#/products">Keep them</a>}</div>
    {problem && <Notice tone="error">{problem}</Notice>}
    {starting && <p className="door-aside">Didn’t ask for this? Close this page and nothing will be sent.</p>}</Scene>;
}
