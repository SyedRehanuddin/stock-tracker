import { useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { useAuth } from '../app/auth';
import type { Tone } from './answer';
import { Field, Ground, type GroundLine } from './parts';

/** Leads home: to the own products for whoever is signed in. */
export const Brand = () => useMember() ? <Mark href="#/products" name="my products" /> : <Mark href="#/" />;
export function Mark({ href, name = 'home' }: { href: string; name?: string }) {
  return <a className="brand" href={href} aria-label={`BuyYet, ${name}`}><svg viewBox="0 0 32 32" width="32" height="32" aria-hidden><path d="M1 10h11v12h11" fill="none" stroke="currentColor" strokeWidth="5" /><circle cx="24" cy="22" r="6" fill="currentColor" /></svg><span>BuyYet</span></a>;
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
/** Two presses, so nobody signs out by accident. On a narrow phone it also holds Settings, because the header has no room for it there. */
export function Account({ wide = false, current = false }: { /** Only where there is room for it. */ wide?: boolean; current?: boolean }) {
  const auth = useAuth(), [open, setOpen] = useState(false), [failed, setFailed] = useState(false), id = useId(), box = useRef<HTMLDivElement>(null), button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (event: Event) => { if (!box.current?.contains(event.target as Node)) setOpen(false); };
    const key = (event: KeyboardEvent) => { if (event.key === 'Escape') { setOpen(false); button.current?.focus(); } };
    document.addEventListener('pointerdown', outside); document.addEventListener('focusin', outside); document.addEventListener('keydown', key);
    return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('focusin', outside); document.removeEventListener('keydown', key); };
  }, [open]);
  // Without an answer nobody knows whether it worked, and this button is gone. The home page or the demo would then look signed out, so go where it is said.
  const leave = async () => { if (await auth.logout()) return; if (button.current) setFailed(true); else window.location.assign('/#/products'); };
  return <div ref={box} className={'account' + (wide ? ' top-wide' : '')}><button ref={button} type="button" className="account-open" aria-label="Your account" aria-expanded={open} aria-controls={id} data-current={current || undefined} onClick={() => { setFailed(false); setOpen(!open); }}><svg viewBox="0 0 24 24" width="24" height="24" aria-hidden fill="none" stroke="currentColor" strokeWidth="2.4"><circle cx="12" cy="8" r="4.3" /><path d="M3.5 21c.6-4.3 4-6.6 8.5-6.6s7.9 2.3 8.5 6.6" /></svg></button>
    <div id={id} className="account-menu" hidden={!open}>{auth.account && <p>Signed in as <strong>{auth.account.email}</strong></p>}<a className="account-settings" href="/#/settings" onClick={() => setOpen(false)}>Settings</a>
      <button type="button" className="button" disabled={auth.busy || auth.status !== 'authenticated'} onClick={() => void leave()}>{auth.busy ? 'Signing out…' : 'Sign out'}</button>{failed && <p role="alert">That didn’t work. Reload the page and try again.</p>}</div></div>;
}
export function Header({ demo = false, current }: { demo?: boolean; current?: 'products' | 'updates' | 'settings' }) {
  const signedIn = useMember(), member = signedIn && !demo;
  return <header className={'top' + (signedIn || demo ? ' top-member' : '')}><Brand />
    <nav aria-label="Main">{member
      ? <><a href="#/products" aria-current={current === 'products' ? 'page' : undefined}>My products</a><a href="#/updates" aria-current={current === 'updates' ? 'page' : undefined}>Updates</a><a className="top-settings" href="#/settings" aria-current={current === 'settings' ? 'page' : undefined}>Settings</a><Account current={current === 'settings'} /></>
      : <>{demo ? <><a href="#/demo" aria-current={current === 'products' ? 'page' : undefined}>Products</a><a href="#/demo/updates" aria-current={current === 'updates' ? 'page' : undefined}>Updates</a></> : <a className="top-wide" href="#/demo">Demo</a>}{signedIn ? <><a className="button" href="#/products">My products</a><Account wide /></> : <><a href="#/login">Sign in</a><a className="button top-wide" href="#/register">Create account</a><a className="button top-narrow" href="#/register">Sign up</a></>}</>}</nav>
  </header>;
}
/** The page for support by visitors. Its link shows when `ready` is true, which waits until the page can take money. */
const coffee = { address: 'https://buymeacoffee.com/syedrehan', ready: false };
/** Full addresses, because it also stands under a public page. */
export function Footer() {
  const member = useMember();
  return <footer className="foot"><div className="foot-main">{member ? <Mark href="/#/products" name="my products" /> : <Mark href="/#/" />}<nav aria-label="Footer">{member ? <><a href="/#/products">My products</a><a href="/#/updates">Updates</a><a href="/#/settings">Settings</a><a href="/#/home">Home page</a></> : <><a href="/#/demo">Demo</a><a href="/#/register">Create account</a><a href="/#/login">Sign in</a></>}<a href="/#/privacy">Privacy and terms</a></nav></div>
    <div className="foot-small"><p>Not connected to Amazon or Flipkart. Product names and photos belong to their owners.</p><p className="foot-maker"><b>Made by Syed Rehanuddin</b><a href="https://github.com/SyedRehanuddin" target="_blank" rel="noreferrer">GitHub</a><a href="https://www.linkedin.com/in/syedrehanuddin1/" target="_blank" rel="noreferrer">LinkedIn</a><a href="https://github.com/SyedRehanuddin/buyyet" target="_blank" rel="noreferrer">How it is built</a>{coffee.ready && <a href={coffee.address} target="_blank" rel="noreferrer">Buy me a coffee</a>}</p></div></footer>;
}
/**
 * One message that fills the screen: sign in, links from emails, errors, empty pages. The words stand on the line from the
 * logo. A form or an example goes beside them. Yellow asks, green is done, silver says that something is missing.
 */
export function Scene({ title, words, tone = 'wait', line = 'open', head, beside, children }: { title: string; words?: ReactNode; tone?: Tone; line?: GroundLine; head?: ReactNode; beside?: ReactNode; children?: ReactNode }) {
  return <Field tone={tone} as="div" className={'door' + (beside ? '' : ' door-alone')}>{head ?? <Header />}
    <main id="main" className="door-main"><div className="door-words"><h1 tabIndex={-1} className={'headline' + (title.length < 17 ? ' short' : '')} style={{ '--letters': title.length } as CSSProperties}>{title}</h1>{words && <p>{words}</p>}{children}</div>{beside}</main><Ground line={line} /></Field>;
}
/** Shown while something loads. It stays blank for a moment, so a quick answer does not flash a page that nobody can read. */
export function Waiting({ words, head }: { words: string; head?: ReactNode }) {
  const [long, setLong] = useState(false);
  useEffect(() => { const timer = window.setTimeout(() => setLong(true), 6000); return () => window.clearTimeout(timer); }, []);
  return <div className="door door-alone door-wait">{head ?? <Header />}<main id="main" className="door-main"><div className="door-words"><p className="headline">One moment.</p><p role="status">{long ? 'The site was resting and is waking up. This can take a minute.' : words}</p></div></main><Ground line="draw" /></div>;
}
/** Pages without an answer to show: settings and changes. */
export function PlainPage({ children, current, demo, empty = false }: { children: ReactNode; /** With little to say, the price line fills the page down to the footer. */ empty?: boolean; current?: 'products' | 'updates' | 'settings'; demo?: boolean }) {
  return <div className={'plain' + (empty ? ' plain-empty' : '')}><Header current={current} demo={demo} /><main id="main">{children}{empty && <Ground line="open" />}</main><Footer /></div>;
}
