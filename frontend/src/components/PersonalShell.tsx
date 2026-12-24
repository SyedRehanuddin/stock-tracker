import { useState, type ReactNode } from 'react';
import { ArrowUpRight, FlaskConical, LayoutDashboard, ListFilter, LockKeyhole, Menu, UserRound } from 'lucide-react';
import { useAuth } from '../app/auth';
import { Brand, Dialog, ThemeToggle } from './ui';

function PersonalNavigation({ close, current }: { close?: () => void; current: 'dashboard' | 'tracking' | 'watchlist' }) {
  return <nav aria-label="Personal navigation">
    <a href="#/dashboard" aria-current={current === 'dashboard' ? 'page' : undefined} onClick={close}><LayoutDashboard size={18} aria-hidden />Dashboard</a>
    <a href="#/account/watchlist" aria-current={current === 'watchlist' ? 'page' : undefined} onClick={close}><ListFilter size={18} aria-hidden />Watchlist</a>
    <a href="#/account/tracking" aria-current={current === 'tracking' ? 'page' : undefined} onClick={close}><FlaskConical size={18} aria-hidden />Tracking preview</a>
    <a href="#/account" onClick={close}><UserRound size={18} aria-hidden />Your account</a>
    <a href="#/" onClick={close}><FlaskConical size={18} aria-hidden />Fictional demo<ArrowUpRight size={14} aria-hidden /></a>
  </nav>;
}
export function PersonalShell({ children, current = 'dashboard' }: { children: ReactNode; current?: 'dashboard' | 'tracking' | 'watchlist' }) {
  const auth = useAuth();
  const [menu, setMenu] = useState(false);
  return <div className="app-shell personal-shell">
    <a className="skip-link" href="#main-content" onClick={event => { event.preventDefault(); document.getElementById('main-content')?.focus(); }}>Skip to content</a>
    <aside className="sidebar"><Brand href="#/dashboard" label="StockTracker V2 personal dashboard" />
      <div className="workspace"><span className="workspace-monogram">ST</span><div><strong>Your workspace</strong><span>Personal account</span></div></div>
      <span className="nav-heading">Workspace</span><PersonalNavigation current={current} />
      <div className="sidebar-bottom"><div className="personal-identity"><LockKeyhole size={17} aria-hidden /><div><strong>Signed in securely</strong><span>{auth.account?.email}</span></div></div><a className="text-link sidebar-account" href="#/account">Your account</a></div>
    </aside>
    <div className="workspace-main"><header className="topbar"><div className="breadcrumbs"><button className="icon-button mobile-menu" aria-label="Open personal navigation" onClick={() => setMenu(true)}><Menu size={20} aria-hidden /></button><span className="breadcrumb-parent">Your workspace</span><span className="breadcrumb-divider" aria-hidden>/</span><strong>{current === 'tracking' ? 'Tracking preview' : current === 'watchlist' ? 'Watchlist' : 'Dashboard'}</strong></div>
      <div className="topbar-actions"><ThemeToggle /><a className="auth-preview-link" href="#/account"><UserRound size={15} aria-hidden /><span>Your account</span></a><button className="text-link shell-signout" disabled={auth.busy} onClick={() => void auth.logout()}>Sign out</button></div></header>
      <main id="main-content" tabIndex={-1}><div className="page-content">{children}</div></main>
      <footer className="page-footer"><span>StockTracker V2 · Your personal workspace</span><a className="text-link" href="#/">Explore fictional demo <ArrowUpRight size={14} aria-hidden /></a></footer>
    </div>
    <Dialog title="Your workspace" open={menu} onClose={() => setMenu(false)} className="navigation-dialog"><Brand href="#/dashboard" label="StockTracker V2 personal dashboard" /><PersonalNavigation current={current} close={() => setMenu(false)} /><p className="muted">Personal account · saved non-live observations</p></Dialog>
  </div>;
}
