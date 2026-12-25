import { useEffect, useState, type FormEvent } from 'react';
import { useAuth } from '../app/auth';
import { AuthError, validateCredentials } from '../lib/browser-auth';
import { homeProducts } from './demo-data';
import { Scene } from './Frame';
import { Notice, Photo } from './parts';

export function SignIn({ register }: { register: boolean }) {
  const auth = useAuth(), [email, setEmail] = useState(''), [password, setPassword] = useState(''), [shown, setShown] = useState(false), [problem, setProblem] = useState(''), [now, setNow] = useState(Date.now);
  const insecure = window.location.protocol !== 'https:', wait = Math.max(0, Math.ceil((auth.retryAt - now) / 1000)), length = Array.from(password).length;
  const locked = insecure || auth.busy || auth.status === 'checking' || auth.needsCheck || wait > 0;
  useEffect(() => {
    if (auth.retryAt <= Date.now()) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [auth.retryAt]);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (locked) return;
    setProblem('');
    let credentials;
    try { credentials = validateCredentials({ email, password }, register); }
    catch (failure) { setProblem(failure instanceof AuthError ? failure.message : 'Check your email and password.'); return; }
    setPassword('');
    const here = window.location.hash;
    // The site may have moved on by itself already, and a click made since then must not be undone.
    if (await (register ? auth.register(credentials) : auth.login(credentials)) && window.location.hash === here) window.location.hash = register ? '#/login' : '#/products';
  }
  const error = problem || (!insecure && auth.error?.message);
  return <Scene tone={register ? 'buy' : 'wait'} title={register ? 'Name your price.' : 'Welcome back.'} words={register ? 'Create an account, paste a product link and set a target. It\u00a0is\u00a0free.' : 'Sign in to see what to buy today.'}
    beside={<form className="door-form" onSubmit={event => void submit(event)} aria-busy={auth.busy} aria-label={register ? 'Create account' : 'Sign in'}>
        {insecure ? <Notice>Accounts need the secure address, which starts with https. The demo works here.</Notice> : auth.notice ? <Notice>{auth.notice}</Notice> : null}
        <label>Email<input type="email" required autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={254} value={email} onChange={event => setEmail(event.target.value)} /></label>
        <label>Password<span className="secret"><input aria-label="Password" type={shown ? 'text' : 'password'} required autoComplete={register ? 'new-password' : 'current-password'} maxLength={256} value={password} onChange={event => setPassword(event.target.value)} aria-describedby={register ? 'password-help' : undefined} /><button type="button" className="text-button" aria-pressed={shown} onClick={() => setShown(old => !old)}>{shown ? 'Hide' : 'Show'}</button></span></label>
        {register && <p id="password-help" className="small">{length === 0 ? 'At least 15 characters. A short sentence is easy to remember.' : length < 15 ? `${15 - length} more ${length === 14 ? 'character' : 'characters'} to go.` : 'Long enough.'}</p>}
        {!register && <p className="forgot"><a href="#/forgot">Forgot password?</a></p>}
        <button className="button" disabled={locked}>{auth.busy ? 'One moment…' : register ? 'Create account' : 'Sign in'}</button>
        {wait > 0 ? <Notice tone="error">Too many tries. Try again in {wait > 90 ? `${Math.ceil(wait / 60)} minutes` : `${wait} seconds`}.</Notice> : error && <Notice tone="error">{error}</Notice>}
        {auth.needsCheck && !insecure && <button type="button" className="button button-line" disabled={auth.checking} onClick={() => void auth.refresh()}>{auth.checking ? 'Looking…' : 'Try again'}</button>}
        {register && <p className="small">By creating an account you accept the <a href="#/privacy">privacy and terms</a>.</p>}
        <p>{register ? 'Already have an account?' : 'New here?'} <a href={register ? '#/login' : '#/register'}>{register ? 'Sign in' : 'Create an account'}</a>, or <a href="#/demo">try the demo</a>.</p>
      </form>}><div className="door-photos" aria-hidden>{homeProducts.map(item => <Photo key={item.id} product={item} morph={false} />)}</div></Scene>;
}
