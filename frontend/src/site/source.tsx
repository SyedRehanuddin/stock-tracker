import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useAuth } from '../app/auth';
import { AuthError } from '../lib/browser-auth';
import { codesOf, shared, type Details, type Line, type Match, type Point, type Product, type ProductList, type Purchase, type Shared, type Update, type WatchSettings } from '../lib/tracker';
import { demoHistory, demoLines, demoProducts, enoughForDemo, liveDemo } from './demo-data';
import { demoDetails, demoUpdates } from './demo-details';

/** The same pages run on the signed-in account and on the demo. Only this object differs. */
export interface Store {
  demo: boolean;
  /** The prices and their history are a labelled sample, not read by the tracker. */
  sample: boolean;
  base: string;
  list: ProductList | null;
  error: string;
  reload: () => void;
  history: (id: string, signal: AbortSignal) => Promise<Point[]>;
  details: (id: string, signal: AbortSignal) => Promise<Details>;
  /** The prices at each of its two shops. */
  lines: (id: string, signal: AbortSignal) => Promise<Line[]>;
  updates: (signal: AbortSignal) => Promise<Update[]>;
  add: (link: string, settings: WatchSettings) => Promise<Product>;
  change: (id: string, settings: WatchSettings) => Promise<Product>;
  remove: (id: string) => Promise<void>;
  check: (id: string) => Promise<Product>;
  /** Make or stop the public page of a product. */
  share: (id: string, on: boolean) => Promise<Product>;
  /** Compare it with another shop: look at the link, join it after a yes, or stop. */
  match: (id: string, link: string) => Promise<Match>;
  join: (id: string, asin: string) => Promise<Product>;
  leave: (id: string, asin: string) => Promise<Product>;
  /** Moves a product from the list to the bought ones. */
  buy: (id: string, paid: string, asin?: string) => Promise<Purchase>;
  bought: (signal: AbortSignal) => Promise<Purchase[]>;
  correct: (id: string, paid: string) => Promise<Purchase>;
  forget: (id: string) => Promise<void>;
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
/** Once a message can reach them, the next round checks everything again. */
const going = (items: Product[]) => items.map(item => item.stopped ? { ...item, stopped: false } : item);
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
  const lines = useCallback((id: string, signal: AbortSignal) => guard(tracker.lines(id, signal)), [guard, tracker]);
  const updates = useCallback((signal: AbortSignal) => guard(tracker.updates(signal)), [guard, tracker]);
  const bought = useCallback((signal: AbortSignal) => guard(tracker.bought(signal)), [guard, tracker]);
  const store = useMemo<Store>(() => ({
    demo: false, sample: false, base: '#/products', list, error, reload,
    history, details, lines, updates,
    add: async (link, settings) => { const next = await guard(tracker.add(link, settings)); setList(old => old && { ...old, items: [...old.items, next] }); return next; },
    change: async (id, settings) => { const next = await guard(tracker.change(id, settings)); setList(old => swap(old, next)); return next; },
    remove: async id => { await guard(tracker.remove(id)); setList(old => old && { ...old, items: old.items.filter(item => item.id !== id) }); },
    check: async id => {
      try { const next = await guard(tracker.check(id)); setList(old => swap(old, next)); return next; }
      // Without this a product that has no price yet would go on saying "Checking."
      catch (failure) {
        const wrong = failure instanceof AuthError && failure.kind === 'validation';
        setList(old => old && { ...old, items: old.items.map(item => item.id === id && item.checked_at === null ? { ...item, failed_checks: item.failed_checks + 1, wrong_link: wrong } : item) });
        throw failure;
      }
    },
    share: async (id, on) => { const next = await guard(on ? tracker.share(id) : tracker.unshare(id)); setList(old => swap(old, next)); return next; },
    match: (id, link) => guard(tracker.match(id, link)),
    // If the other one was on the list by itself, the two rows become one.
    join: async (id, asin) => { const next = await guard(tracker.join(id, asin)); setList(old => old && { ...old, items: old.items.filter(item => item.id === id || !codesOf(item).includes(asin)).map(item => item.id === id ? next : item) }); return next; },
    leave: async (id, asin) => { const next = await guard(tracker.leave(id, asin)); setList(old => swap(old, next)); return next; },
    bought, correct: (id, paid) => guard(tracker.correct(id, paid)), forget: id => guard(tracker.forget(id)),
    buy: async (id, paid, asin) => { const next = await guard(tracker.buy(id, paid, asin)); setList(old => old && { ...old, items: old.items.filter(item => item.id !== id) }); return next; },
    setTelegram: linked => { setList(old => old && { ...old, telegram_linked: linked, items: linked ? going(old.items) : old.items }); if (!linked) reload(); },
    setEmail: on => { setList(old => old && { ...old, email_alerts: on, items: on ? going(old.items) : old.items }); if (!on) reload(); },
  }), [list, error, reload, history, details, lines, updates, bought, guard, tracker]);
  return <StoreContext value={store}>{children}</StoreContext>;
}

export const sampleHistory = async (id: string) => demoHistory(id);
const refuse = () => Promise.reject(new AuthError('blocked', 'The demo products are fixed. Create a free account to track your own.'));
/** The demo products the tracker really follows. Empty when it has none, or does not answer in time. */
export async function readDemo(signal: AbortSignal, transport: typeof fetch = (...request) => fetch(...request)): Promise<Shared[]> {
  try {
    const response = await transport('/api/tracker/demo', { headers: { Accept: 'application/json' }, credentials: 'omit', cache: 'no-store', redirect: 'error', referrerPolicy: 'same-origin', signal: AbortSignal.any([signal, AbortSignal.timeout(4000)]) });
    const found: unknown = response.ok ? await response.json() : [];
    return Array.isArray(found) ? liveDemo(found.map(shared)) : [];
  } catch { return []; }
}
let asked: Promise<Shared[]> | null = null;
/** Asked once. The home page asks too, so the demo opens without a wait. */
export const askDemo = () => asked ??= readDemo(new AbortController().signal);
/** `open` says that a demo page is shown, so the other pages ask the server for nothing. */
export function DemoStore({ children, open }: { children: ReactNode; open: boolean }) {
  // null while it is not known yet whether there are real prices; an empty list means the sample is shown.
  const [live, setLive] = useState<Shared[] | null>(null), [items, setItems] = useState<Product[] | null>(null), waiting = open && live === null;
  useEffect(() => {
    if (!waiting) return;
    let left = false;
    // The samples are as good to try as the real prices, so nobody waits long for those.
    void Promise.race([askDemo(), new Promise<Shared[]>(done => window.setTimeout(() => done([]), 1200))]).then(found => {
      if (left) return;
      const use = enoughForDemo(found) ? found : [];
      setLive(use); setItems(use.length ? use.map(entry => entry.product) : demoProducts);
    });
    return () => { left = true; };
  }, [waiting]);
  // These stay the same while a target moves, so the graphs are not read again.
  const { sample, start, pointsOf, history, details, lines } = useMemo(() => {
    const real = new Map((live ?? []).map(entry => [entry.product.id, entry])), pointsOf = (id: string) => real.get(id)?.points ?? demoHistory(id);
    return { sample: !real.size, start: real.size ? live!.map(entry => entry.product) : demoProducts, pointsOf, history: async (id: string) => pointsOf(id), details: async (id: string) => real.get(id)?.details ?? demoDetails(id), lines: async (id: string) => real.get(id)?.lines ?? demoLines(id) };
  }, [live]);
  const store = useMemo<Store>(() => ({
    demo: true, sample, base: '#/demo', list: items && { items, capacity: start.length, telegram_linked: true, email_alerts: false, email_ready: false }, error: '', reload: () => setItems(start),
    history, details, lines, updates: async () => demoUpdates(items ?? [], pointsOf, sample),
    add: refuse, check: refuse, share: refuse, match: refuse, join: refuse, leave: refuse, buy: refuse, correct: refuse, forget: refuse, bought: async () => [],
    change: async (id, settings) => {
      const current = items?.find(item => item.id === id);
      if (!current) throw new AuthError('not-found', 'This product isn’t in the demo.');
      const next = { ...current, ...('pin' in settings ? { pin: settings.pin ?? null } : {}), ...('target' in settings ? { target: settings.target ? Number(settings.target) : null } : {}), ...('paused' in settings ? { paused: settings.paused === true } : {}) };
      setItems(old => old && old.map(item => item.id === id ? next : item));
      return next;
    },
    remove: async id => { setItems(old => old && old.filter(item => item.id !== id)); },
    setTelegram: () => {}, setEmail: () => {},
  }), [items, sample, start, pointsOf, history, details, lines]);
  return <StoreContext value={store}>{children}</StoreContext>;
}
