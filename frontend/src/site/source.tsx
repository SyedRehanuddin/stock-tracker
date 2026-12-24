import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useAuth } from '../app/auth';
import { AuthError } from '../lib/browser-auth';
import type { Details, Point, Product, ProductList, Update, WatchSettings } from '../lib/tracker';
import { demoHistory, demoProducts } from './demo-data';
import { demoDetails, demoUpdates } from './demo-details';

/** The same pages run on the signed-in account and on the demo. Only this object differs. */
export interface Store {
  demo: boolean;
  base: string;
  list: ProductList | null;
  error: string;
  reload: () => void;
  history: (id: string, signal: AbortSignal) => Promise<Point[]>;
  details: (id: string, signal: AbortSignal) => Promise<Details>;
  updates: (signal: AbortSignal) => Promise<Update[]>;
  add: (link: string, settings: WatchSettings) => Promise<Product>;
  change: (id: string, settings: WatchSettings) => Promise<Product>;
  remove: (id: string) => Promise<void>;
  check: (id: string) => Promise<Product>;
  /** Make or stop the public page of a product. */
  share: (id: string, on: boolean) => Promise<Product>;
  setTelegram: (linked: boolean) => void;
  setEmail: (on: boolean) => void;
}
const StoreContext = createContext<Store | null>(null);
export function useStore(): Store {
  const store = useContext(StoreContext);
  if (!store) throw new Error('Product store is missing.');
  return store;
}
export const message = (error: unknown) => error instanceof AuthError ? error.message : 'Something went wrong. Try again.';
const swap = (list: ProductList | null, next: Product) => list && { ...list, items: list.items.map(item => item.id === next.id ? next : item) };

export function AccountStore({ children }: { children: ReactNode }) {
  const { tracker, account, rejectRead } = useAuth();
  const owner = account!.id;
  const [list, setList] = useState<ProductList | null>(null), [error, setError] = useState(''), [round, setRound] = useState(0);
  const guard = useCallback(async <T,>(work: Promise<T>): Promise<T> => {
    try { return await work; }
    catch (failure) {
      if (failure instanceof AuthError && failure.kind === 'session-expired') rejectRead(owner, failure);
      throw failure;
    }
  }, [owner, rejectRead]);
  useEffect(() => {
    const controller = new AbortController();
    guard(tracker.list(controller.signal)).then(next => { setList(next); setError(''); }).catch((failure: unknown) => { if (!controller.signal.aborted) setError(message(failure)); });
    return () => controller.abort();
  }, [tracker, guard, round]);
  const reload = useCallback(() => setRound(n => n + 1), []);
  useEffect(() => {
    const wake = () => { if (document.visibilityState === 'visible') reload(); };
    const timer = window.setInterval(wake, 5 * 60_000);
    document.addEventListener('visibilitychange', wake);
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', wake); };
  }, [reload]);
  const history = useCallback((id: string, signal: AbortSignal) => guard(tracker.history(id, signal)), [guard, tracker]);
  const details = useCallback((id: string, signal: AbortSignal) => guard(tracker.details(id, signal)), [guard, tracker]);
  const updates = useCallback((signal: AbortSignal) => guard(tracker.updates(signal)), [guard, tracker]);
  const store = useMemo<Store>(() => ({
    demo: false, base: '#/products', list, error, reload,
    history, details, updates,
    add: async (link, settings) => { const next = await guard(tracker.add(link, settings)); setList(old => old && { ...old, items: [...old.items, next] }); return next; },
    change: async (id, settings) => { const next = await guard(tracker.change(id, settings)); setList(old => swap(old, next)); return next; },
    remove: async id => { await guard(tracker.remove(id)); setList(old => old && { ...old, items: old.items.filter(item => item.id !== id) }); },
    check: async id => { const next = await guard(tracker.check(id)); setList(old => swap(old, next)); return next; },
    share: async (id, on) => { const next = await guard(on ? tracker.share(id) : tracker.unshare(id)); setList(old => swap(old, next)); return next; },
    setTelegram: linked => setList(old => old && { ...old, telegram_linked: linked }),
    setEmail: on => setList(old => old && { ...old, email_alerts: on }),
  }), [list, error, reload, history, details, updates, guard, tracker]);
  return <StoreContext value={store}>{children}</StoreContext>;
}

export const sampleHistory = async (id: string) => demoHistory(id);
const sampleDetails = async (id: string) => demoDetails(id);
const refuse = () => Promise.reject(new AuthError('blocked', 'The demo has three fixed products. Create a free account to track your own.'));
export function DemoStore({ children }: { children: ReactNode }) {
  const [items, setItems] = useState(demoProducts);
  const store = useMemo<Store>(() => ({
    demo: true, base: '#/demo', list: { items, capacity: 5, telegram_linked: true, email_alerts: false, email_ready: false }, error: '', reload: () => setItems(demoProducts),
    history: sampleHistory, details: sampleDetails, updates: async () => demoUpdates(items),
    add: refuse, check: refuse, share: refuse,
    change: async (id, settings) => {
      const current = items.find(item => item.id === id);
      if (!current) throw new AuthError('not-found', 'This product is not in the demo.');
      const next = { ...current, ...('pin' in settings ? { pin: settings.pin ?? null } : {}), ...('target' in settings ? { target: settings.target ? Number(settings.target) : null } : {}), ...('paused' in settings ? { paused: settings.paused === true } : {}) };
      setItems(old => old.map(item => item.id === id ? next : item));
      return next;
    },
    remove: async id => { setItems(old => old.filter(item => item.id !== id)); },
    setTelegram: () => {}, setEmail: () => {},
  }), [items]);
  return <StoreContext value={store}>{children}</StoreContext>;
}
