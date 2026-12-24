import type { ReactNode } from 'react';
import { useAuth } from '../app/auth';

export const Brand = () => <Mark href="#/" />;
export function Mark({ href }: { href: string }) {
  return <a className="brand" href={href} aria-label="Stock Tracker, home"><svg viewBox="0 0 30 30" width="30" height="30" aria-hidden><path d="M2 7h9v8h9v8h8" fill="none" stroke="currentColor" strokeWidth="5" /></svg><span>Stock Tracker</span></a>;
}
export function Header({ demo = false, current }: { demo?: boolean; current?: 'products' | 'updates' | 'settings' }) {
  const { status } = useAuth(), member = status === 'authenticated' && !demo;
  return <header className={'top' + (status === 'authenticated' || demo ? ' top-member' : '')}><Brand />
    <nav aria-label="Main">{member
      ? <><a href="#/products" aria-current={current === 'products' ? 'page' : undefined}>My products</a><a href="#/updates" aria-current={current === 'updates' ? 'page' : undefined}>Updates</a><a href="#/settings" aria-current={current === 'settings' ? 'page' : undefined}>Settings</a></>
      : <>{demo ? <><a className="top-wide" href="#/demo">Demo products</a><a href="#/demo/updates" aria-current={current === 'updates' ? 'page' : undefined}>Updates</a></> : <a className="top-wide" href="#/demo">Demo</a>}{status === 'authenticated' ? <a className="button" href="#/products">My products</a> : <><a href="#/login">Sign in</a><a className="button top-wide" href="#/register">Create account</a></>}</>}</nav>
  </header>;
}
export function Footer() {
  return <footer className="foot"><Brand /><p>A price watcher for Amazon.in. Not connected to Amazon. Product names and photos belong to their owners.</p><nav aria-label="Footer"><a href="#/demo">Demo</a><a href="#/register">Create account</a><a href="#/login">Sign in</a></nav></footer>;
}
/** Pages without an answer to show: settings, sign in, messages. */
export function PlainPage({ children, current, demo }: { children: ReactNode; current?: 'products' | 'updates' | 'settings'; demo?: boolean }) {
  return <div className="plain"><Header current={current} demo={demo} /><main id="main">{children}</main></div>;
}
