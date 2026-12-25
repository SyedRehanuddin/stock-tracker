export type SiteRoute = { page: 'home' | 'welcome' | 'products' | 'updates' | 'bought' | 'settings' | 'login' | 'register' | 'forgot' | 'demo' | 'demo-updates' | 'privacy' | 'missing' } | { page: 'reset'; code: string } | { page: 'email'; action: 'confirm' | 'stop'; code: string } | { page: 'product' | 'demo-product'; id: string };
const pages: Record<string, SiteRoute['page']> = {
  // Whoever is signed in starts on their own products. The home page keeps an address of its own for them.
  '/': 'home', '/home': 'welcome', '/products': 'products', '/updates': 'updates', '/bought': 'bought', '/settings': 'settings', '/login': 'login', '/register': 'register', '/forgot': 'forgot', '/demo': 'demo', '/demo/updates': 'demo-updates', '/privacy': 'privacy',
  // Addresses of the earlier pages, so old bookmarks still open something useful.
  '/live': 'products', '/account': 'settings', '/dashboard': 'products', '/watchlist': 'demo', '/account/watchlist': 'products',
};
export function siteRoute(hash: string): SiteRoute {
  const path = hash.replace(/^#/, '').replace(/(.)\/$/, '$1') || '/';
  if (Object.hasOwn(pages, path)) return { page: pages[path] } as SiteRoute;
  const link = /^\/reset\/([A-Za-z0-9_-]{1,200})$/.exec(path);
  if (link) return { page: 'reset', code: link[1] };
  const mail = /^\/email\/(confirm|stop)\/([A-Za-z0-9_-]{1,200})$/.exec(path);
  if (mail) return { page: 'email', action: mail[1] as 'confirm' | 'stop', code: mail[2] };
  const one = /^\/(products|demo)\/([a-z0-9-]{1,40})$/i.exec(path);
  return one ? { page: one[1] === 'demo' ? 'demo-product' : 'product', id: one[2] } : { page: 'missing' };
}
/** Pages that belong to an account. */
export const needsAccount = (route: SiteRoute) => ['products', 'product', 'updates', 'bought', 'settings'].includes(route.page);
