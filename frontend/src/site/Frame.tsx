import { useEffect, useState, type ReactNode } from 'react';
import { useAuth } from '../app/auth';
import type { Tone } from './answer';
import { Field, Ground, type GroundLine } from './parts';

/** Leads home: to the own products for whoever is signed in. */
export const Brand = () => useMember() ? <Mark href="#/products" name="my products" /> : <Mark href="#/" />;
export function Mark({ href, name = 'home' }: { href: string; name?: string }) {
  return <a className="brand" href={href} aria-label={`Stock Tracker, ${name}`}><svg viewBox="0 0 32 32" width="32" height="32" aria-hidden><path d="M1 10h11v12h11" fill="none" stroke="currentColor" strokeWidth="5" /><circle cx="24" cy="22" r="6" fill="currentColor" /></svg><span>Stock Tracker</span></a>;
}
const HINT = 'stocktracker.member';
/** Signed in, or most likely so. The server can need a minute to say it, and until then people should not see the visitors' buttons. */
export function useMember() {
  const { status } = useAuth(), known = status === 'authenticated';
  useEffect(() => {
    try { if (known) localStorage.setItem(HINT, '1'); else if (status === 'anonymous') localStorage.removeItem(HINT); } catch { /* Then the visitors' buttons show for a moment. */ }
  }, [known, status]);
  if (status !== 'checking') return known;
  try { return localStorage.getItem(HINT) === '1'; } catch { return false; }
}
export function Header({ demo = false, current }: { demo?: boolean; current?: 'products' | 'updates' | 'settings' }) {
  const signedIn = useMember(), member = signedIn && !demo;
  return <header className={'top' + (signedIn || demo ? ' top-member' : '')}><Brand />
    <nav aria-label="Main">{member
      ? <><a href="#/products" aria-current={current === 'products' ? 'page' : undefined}>My products</a><a href="#/updates" aria-current={current === 'updates' ? 'page' : undefined}>Updates</a><a href="#/settings" aria-current={current === 'settings' ? 'page' : undefined}>Settings</a></>
      : <>{demo ? <><a href="#/demo" aria-current={current === 'products' ? 'page' : undefined}>Products</a><a href="#/demo/updates" aria-current={current === 'updates' ? 'page' : undefined}>Updates</a></> : <a className="top-wide" href="#/demo">Demo</a>}{signedIn ? <a className="button" href="#/products">My products</a> : <><a href="#/login">Sign in</a><a className="button top-wide" href="#/register">Create account</a></>}</>}</nav>
  </header>;
}
/** Full addresses, because it also stands under a public page. */
export function Footer() {
  const member = useMember();
  return <footer className="foot"><div className="foot-main">{member ? <Mark href="/#/products" name="my products" /> : <Mark href="/#/" />}<nav aria-label="Footer">{member ? <><a href="/#/products">My products</a><a href="/#/updates">Updates</a><a href="/#/settings">Settings</a><a href="/#/home">Home page</a></> : <><a href="/#/demo">Demo</a><a href="/#/register">Create account</a><a href="/#/login">Sign in</a></>}<a href="/#/privacy">Privacy and terms</a></nav></div>
    <div className="foot-small"><p>Not connected to Amazon or Flipkart. Product names and photos belong to their owners.</p><p className="foot-maker"><b>Made by Syed Rehanuddin</b><a href="https://github.com/SyedRehanuddin" target="_blank" rel="noreferrer">GitHub</a><a href="https://www.linkedin.com/in/syedrehanuddin1/" target="_blank" rel="noreferrer">LinkedIn</a><a href="https://github.com/SyedRehanuddin/stock-tracker" target="_blank" rel="noreferrer">How it is built</a></p></div></footer>;
}
/**
 * One message that fills the screen: sign in, links from emails, errors, empty pages. The words stand on the line from the
 * logo. A form or an example goes beside them. Yellow asks, green is done, silver says that something is missing.
 */
export function Scene({ title, words, tone = 'wait', line = 'open', head, beside, children }: { title: string; words?: ReactNode; tone?: Tone; line?: GroundLine; head?: ReactNode; beside?: ReactNode; children?: ReactNode }) {
  return <Field tone={tone} as="div" className={'door' + (beside ? '' : ' door-alone')}>{head ?? <Header />}
    <main id="main" className="door-main"><div className="door-words"><h1 tabIndex={-1} className="headline">{title}</h1>{words && <p>{words}</p>}{children}</div>{beside}</main><Ground line={line} /></Field>;
}
/** Shown while something loads. It stays blank for a moment, so a quick answer does not flash a page that nobody can read. */
export function Waiting({ words, head }: { words: string; head?: ReactNode }) {
  const [long, setLong] = useState(false);
  useEffect(() => { const timer = window.setTimeout(() => setLong(true), 6000); return () => window.clearTimeout(timer); }, []);
  return <div className="door door-alone door-wait">{head ?? <Header />}<main id="main" className="door-main"><div className="door-words"><p className="headline">One moment.</p><p role="status">{long ? 'The site was resting and is waking up. This can take a minute.' : words}</p></div></main><Ground line="draw" /></div>;
}
/** Pages without an answer to show: settings and changes. */
export function PlainPage({ children, current, demo }: { children: ReactNode; current?: 'products' | 'updates' | 'settings'; demo?: boolean }) {
  return <div className="plain"><Header current={current} demo={demo} /><main id="main">{children}</main><Footer /></div>;
}
