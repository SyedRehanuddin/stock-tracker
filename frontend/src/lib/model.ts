import type { Availability } from './contracts';

interface FilterableEntry {
  label: string | null;
  product: { display_name: string };
  latest: { availability: string } | null;
}
export function filterEntries<T extends FilterableEntry>(entries: T[], query: string, state: string): T[] {
  const needle = query.trim().toLocaleLowerCase();
  return entries.filter(entry =>
    (state === 'ALL' || (entry.latest?.availability ?? 'UNKNOWN') === state) &&
    (entry.product.display_name + ' ' + (entry.label ?? '')).toLocaleLowerCase().includes(needle));
}
export type Route =
  | { page: 'product'; id: string; tab: 'overview' | 'history' | 'events' }
  | { page: 'dashboard' | 'live' | 'personal-dashboard' | 'personal-watchlist' | 'tracking' | 'watchlist' | 'events' | 'notifications' | 'settings' | 'login' | 'register' | 'account' | 'recover' | 'reset-password' | 'verify-email' | 'not-found' };
export function parseRoute(hash: string): Route {
  const path = hash.replace(/^#/, '') || '/';
  const pages: Record<string, Exclude<Route['page'], 'product'>> = {
    '/': 'dashboard', '/live': 'live', '/watchlist': 'watchlist', '/events': 'events',
    '/notifications': 'notifications', '/settings': 'settings', '/login': 'login', '/register': 'register',
    '/account': 'account', '/app': 'account',
    '/dashboard': 'personal-dashboard',
    '/account/tracking': 'tracking',
    '/account/watchlist': 'personal-watchlist',
    '/recover': 'recover', '/reset-password': 'reset-password', '/verify-email': 'verify-email',
  };
  if (Object.hasOwn(pages, path)) return { page: pages[path] };
  const match = /^\/watchlist\/([^/]+)(?:\/(history|events))?$/.exec(path);
  if (match) {
    try {
      const id = decodeURIComponent(match[1]);
      if (!id || /[/\\]/u.test(id) || Array.from(id).some(char => char.charCodeAt(0) < 32)) return { page: 'not-found' };
      return { page: 'product', id, tab: match[2] === 'history' ? 'history' : match[2] === 'events' ? 'events' : 'overview' };
    } catch { /* malformed percent encoding is not a product */ }
  }
  return { page: 'not-found' };
}
export const productName = (name: string) => name.replace(/^\[SIMULATED\]\s*/, '');
export const productHref = (id: string) => '#/watchlist/' + encodeURIComponent(id);
export const shortTime = (value: string) => new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' }).format(new Date(value)) + ' UTC';
export const fullTime = (value: string) => new Intl.DateTimeFormat('en-GB', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'UTC' }).format(new Date(value)) + ' UTC';
export const statusLabel: Record<Availability, string> = { AVAILABLE: 'Available', UNAVAILABLE: 'Unavailable', UNKNOWN: 'Unknown' };
