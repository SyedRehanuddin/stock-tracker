import { useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { useAuth } from '../app/auth';
import { AlertEmails, ChoosePassword, Forgot } from './Forgotten';
import { Scene, useMember, Waiting } from './Frame';
import { Bought } from './Bought';
import { Home } from './Home';
import { calm } from './parts';
import { Privacy } from './Privacy';
import { ProductPage } from './ProductPage';
import { Products } from './Products';
import { needsAccount, siteRoute, type SiteRoute } from './route';
import { Settings } from './Settings';
import { SharedPage } from './SharedPage';
import { SignIn } from './SignIn';
import { AccountStore, DemoStore } from './source';
import { Updates } from './Updates';
import { useVisit } from './visit';

const titles: Record<SiteRoute['page'], string> = { home: 'Is it a good price today?', welcome: 'Is it a good price today?', products: 'My products', product: 'Product', updates: 'What changed', bought: 'What you bought', settings: 'Settings', login: 'Sign in', register: 'Create account', forgot: 'Forgot password', reset: 'New password', email: 'Price alerts by email', demo: 'Demo', 'demo-updates': 'What changed in the demo', 'demo-product': 'Demo product', privacy: 'Privacy and terms', missing: 'Page not found' };
function useHash() {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const places = new Map<string, number>();
    let current = window.location.hash;
    // A visited entry carries a mark, which tells going back apart from following a link.
    const visited = () => { const seen = (window.history.state as { seen?: boolean } | null)?.seen === true; window.history.replaceState({ seen: true }, ''); return seen; };
    visited();
    const remember = () => { places.set(current, window.scrollY); };
    const changed = () => {
      const next = window.location.hash, returning = visited() && places.has(next);
      const show = () => { flushSync(() => setHash(next)); window.scrollTo({ top: returning ? places.get(next) : 0, behavior: 'instant' }); };
      current = next;
      if (document.startViewTransition && !calm()) document.startViewTransition(show).ready.catch(() => { /* A newer page change took over. */ }); else show();
    };
    window.addEventListener('scrollend', remember); window.addEventListener('hashchange', changed);
    return () => { window.removeEventListener('scrollend', remember); window.removeEventListener('hashchange', changed); };
  }, []);
  return hash;
}
/** The server rests at night and needs up to a minute. The page asks again by itself, for about three minutes. */
function Asleep() {
  const auth = useAuth(), { checking, refresh } = auth, tries = useRef(0);
  useEffect(() => {
    if (checking || tries.current >= 20) return;
    const timer = window.setTimeout(() => { tries.current++; void refresh(); }, 8000);
    return () => window.clearTimeout(timer);
  }, [checking, refresh]);
  return <Scene title="Waking up." words={<span role="status">The site was resting, or your internet is off. It can take a minute. This page tries again by itself.</span>} tone="none" line="draw"><div className="actions"><button className="button" disabled={checking} onClick={() => void refresh()}>{checking ? 'Trying…' : 'Try now'}</button><a className="button button-line" href="#/home">Go to the home page</a></div></Scene>;
}
function Page({ route }: { route: SiteRoute }) {
  const auth = useAuth(), member = auth.status === 'authenticated' && auth.account, signedIn = useMember();
  if (route.page === 'home' || route.page === 'welcome') return <Home />;
  if (route.page === 'demo') return <Products />;
  if (route.page === 'demo-updates') return <Updates />;
  if (route.page === 'demo-product') return <ProductPage id={route.id} />;
  if (route.page === 'login' || route.page === 'register') return <SignIn key={route.page} register={route.page === 'register'} />;
  if (route.page === 'privacy') return <Privacy />;
  if (route.page === 'forgot') return <Forgot />;
  if (route.page === 'reset') return <ChoosePassword key={route.code} code={route.code} />;
  if (route.page === 'email') return <AlertEmails key={route.action + route.code} action={route.action} code={route.code} />;
  if (needsAccount(route)) {
    if (member) return route.page === 'product' ? <ProductPage id={route.id} /> : route.page === 'updates' ? <Updates /> : route.page === 'bought' ? <Bought /> : route.page === 'settings' ? <Settings /> : <Products />;
    if (auth.status === 'checking') return <Waiting words="Checking your sign-in." />;
    if (auth.error?.kind === 'unavailable') return <Asleep />;
    return <Scene title={auth.error ? 'No answer.' : 'Not signed in.'} words={auth.error?.message ?? 'Sign in to see your products.'} tone="none" line="cut"><div className="actions"><button className="button" disabled={auth.checking} onClick={() => void auth.refresh()}>{auth.checking ? 'Looking…' : 'Try again'}</button><a className="button button-line" href="#/home">Go to the home page</a></div></Scene>;
  }
  return <Scene title="Nothing here." words="This page doesn’t exist. The address may have a typing mistake." tone="none" line="cut"><div className="actions">{signedIn ? <a className="button" href="#/products">Open my products</a> : <a className="button" href="#/home">Go to the home page</a>}{signedIn ? <a className="button button-line" href="#/home">Go to the home page</a> : <a className="button button-line" href="#/demo">Open the demo</a>}</div></Scene>;
}
export function Site() {
  // A public page has a real address, because LinkedIn and WhatsApp cannot read what comes after a #.
  const place = /^\/p\/([^/]+)$/.exec(window.location.pathname);
  useVisit(place ? 'shared' : null);
  return place ? <SharedPage code={place[1]} /> : <Pages />;
}
function Pages() {
  const auth = useAuth(), asked = siteRoute(useHash()), own = useMember() && asked.page === 'home', route: SiteRoute = own ? { page: 'products' } : asked, key = JSON.stringify(route), shown = useRef(key);
  const member = auth.status === 'authenticated' && auth.account ? auth.account.id : null;
  useVisit(route.page === 'home' || route.page === 'welcome' ? 'home' : route.page.startsWith('demo') ? 'demo' : route.page === 'register' ? 'register' : null);
  useEffect(() => {
    // The sample products are for visitors.
    if (own) window.location.replace('#/products');
    if (needsAccount(route) && auth.status === 'anonymous') window.location.replace('#/login');
    if (member && (route.page === 'login' || route.page === 'register')) window.location.replace('#/products');
  }, [key, own, auth.status, member]);
  useEffect(() => {
    // A product page puts the name of the product there itself.
    if (route.page !== 'product' && route.page !== 'demo-product') document.title = titles[route.page] + ' | BuyYet';
    if (shown.current === key) return;
    shown.current = key;
    document.querySelector<HTMLElement>('h1')?.focus({ preventScroll: true });
  }, [key, route.page]);
  const page = <Page route={route} />;
  // The demo keeps its changes while moving between its pages. An account's data is dropped when the account changes.
  return <><a className="skip" href="#main" onClick={event => { event.preventDefault(); const main = document.getElementById('main'); main?.setAttribute('tabindex', '-1'); main?.focus(); }}>Skip to the page</a>
    <DemoStore open={route.page.startsWith('demo')}>{member && needsAccount(route) ? <AccountStore key={member}>{page}</AccountStore> : page}</DemoStore></>;
}
