import { useEffect } from 'react';
import { useAuth } from '../app/auth';

export type Visited = 'home' | 'demo' | 'register' | 'shared';
const told = new Set<Visited>();
/** Tells the server that somebody who is not signed in opened this kind of page, once each time the site is loaded. Nothing about them is sent. */
export function useVisit(page: Visited | null) {
  const { status } = useAuth();
  useEffect(() => {
    if (!page || status !== 'anonymous' || navigator.webdriver || told.has(page)) return;
    told.add(page);
    void fetch('/api/tracker/visit', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ page }), keepalive: true }).catch(() => { /* Only a number is missing. */ });
  }, [page, status]);
}
