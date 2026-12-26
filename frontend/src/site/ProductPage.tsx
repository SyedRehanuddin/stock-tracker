import { useEffect, useRef, useState, type FormEvent } from 'react';
import { checksOf, codesOf, shopOf, type Line, type Point, type Product } from '../lib/tracker';
import { ago, answer, inr, lift, plain, readAmount, shortName } from './answer';
import { Buy } from './Bought';
import { Compare } from './Compare';
import { atShop, verdict } from './two-shops';
import { demoDate } from './demo-data';
import { FullDetails, GoodPriceSection, useDetails } from './Details';
import { Footer, Header, Scene, Waiting } from './Frame';
import { AnswerWords, calm, CopyLine, Field, Ground, lean, Notice, Photo } from './parts';
import { PriceGraph } from './PriceGraph';
import { message, useStore } from './source';
import { Stage, Trace } from './Stage';

const money = (value: number | null) => value === null ? null : String(value);
function TargetAmount({ target, onTarget }: { target: number | null; onTarget: (value: number) => void }) {
  const [text, setText] = useState<string | null>(null), shown = text ?? (target === null ? '' : plain(target)), wrong = text !== null && text.trim() !== '' && readAmount(text) === null;
  const done = () => { const amount = text === null ? null : readAmount(text); if (amount !== null && amount !== target) onTarget(amount); setText(null); };
  return <label className="amount"><span>Buy at or below</span><span className="amount-box">₹<input inputMode="decimal" autoComplete="off" value={shown} maxLength={13} size={Math.max(5, shown.length)} aria-invalid={wrong} onFocus={event => event.target.select()} onChange={event => setText(event.target.value)} onBlur={done} onKeyDown={event => { if (event.key === 'Enter') event.currentTarget.blur(); if (event.key === 'Escape') setText(null); }} /></span></label>;
}
function Pin({ product }: { product: Product }) {
  const { change } = useStore(), [pin, setPin] = useState(product.pin ?? ''), [note, setNote] = useState<{ text: string; bad: boolean } | null>(null), [busy, setBusy] = useState(false);
  async function save(event: FormEvent) {
    event.preventDefault();
    if (pin && !/^[1-9]\d{5}$/.test(pin)) { setNote({ text: 'A PIN code has six digits and doesn’t start with 0.', bad: true }); return; }
    setBusy(true);
    try { await change(product.id, { pin: pin || null }); setNote({ text: pin ? `Prices will be confirmed for ${pin}.` : 'PIN code removed.', bad: false }); }
    catch (failure) { setNote({ text: message(failure), bad: true }); }
    finally { setBusy(false); }
  }
  return <form className="line-form" onSubmit={event => void save(event)}><label>PIN code<input inputMode="numeric" autoComplete="postal-code" maxLength={6} value={pin} onChange={event => { setPin(event.target.value.replace(/\D/g, '')); setNote(null); }} /></label><button className="button button-line" disabled={busy || pin === (product.pin ?? '')}>Save</button><p className="small">The price is checked again for this PIN code when it reaches your target or is back in stock. If that isn’t possible, the message says so.</p>{note && <Notice tone={note.bad ? 'error' : 'plain'}>{note.text}</Notice>}</form>;
}
function Messages({ product }: { product: Product }) {
  const { change, list } = useStore(), [error, setError] = useState(''), [busy, setBusy] = useState(false), off = list && !list.telegram_linked && !list.email_alerts;
  async function turn() { setBusy(true); setError(''); try { await change(product.id, { paused: !product.paused }); } catch (failure) { setError(message(failure)); } finally { setBusy(false); } }
  if (off) return <div className="messages"><h3>Messages</h3><p><strong>None can reach you yet.</strong> Telegram and email are both off. {product.stopped ? 'So this price is no longer checked by itself.' : 'Until one is on, a price is only checked for 7 days.'}</p><a className="button button-line" href="#/settings">Turn one on</a></div>;
  return <div className="messages"><h3>Messages</h3><p role="status">{product.paused ? 'Messages about this product are paused. Its price is still checked.' : 'You get messages about this product.'}</p><button className="button button-line" disabled={busy} onClick={() => void turn()}>{product.paused ? 'Start messages again' : 'Pause messages'}</button>{error && <Notice tone="error">{error}</Notice>}</div>;
}
function Share({ product }: { product: Product }) {
  const { share } = useStore(), [error, setError] = useState(''), [busy, setBusy] = useState(false), [note, setNote] = useState('');
  async function turn(on: boolean) {
    setBusy(true); setError(''); setNote('');
    try { await share(product.id, on); setNote(on ? '' : 'Stopped. The old link no longer works.'); } catch (failure) { setError(message(failure)); } finally { setBusy(false); }
  }
  const link = product.share && `${window.location.origin}/p/${product.share}`;
  return <div className="share"><h3>Public page</h3>
    {link ? <><p>Anyone with this link can open it, without an account.</p><CopyLine text={link} label="Link to the public page" /><div className="actions"><a className="button button-line" href={link} target="_blank" rel="noreferrer">See the page</a><button className="button button-line" disabled={busy} onClick={() => void turn(false)}>Stop sharing</button></div></>
      : <><p>Share the price and its history with a link. Your target, PIN code, email address and other products stay private.</p><button className="button button-line" disabled={busy} onClick={() => void turn(true)}>{busy ? 'One moment…' : 'Make a public link'}</button></>}
    <p role="status" className="share-note">{note}</p>{error && <Notice tone="error">{error}</Notice>}</div>;
}
function Remove({ product }: { product: Product }) {
  const { remove, base } = useStore(), [sure, setSure] = useState(false), [error, setError] = useState('');
  async function go() { try { await remove(product.id); window.location.hash = base; } catch (failure) { setError(message(failure)); } }
  return <div className="remove">{sure ? <><p>Stop watching the {shortName(product)}?</p><div className="actions"><button className="button" onClick={() => void go()}>Yes, stop</button><button className="button button-line" autoFocus onClick={() => setSure(false)}>Keep it</button></div></> : <button className="text-button" onClick={() => setSure(true)}>Stop watching this product</button>}{error && <Notice tone="error">{error}</Notice>}</div>;
}
/** Products whose first check was started from this page, so that coming back does not start another. */
const started = new Set<string>();
function Open({ product: saved }: { product: Product }) {
  const { demo, sample, base, change, check, history, lines: read, reload } = useStore();
  const [draft, setDraft] = useState<number | null>(null), [undo, setUndo] = useState<{ value: number | null } | null>(null), [points, setPoints] = useState<Point[] | null>(null), [lines, setLines] = useState<Line[]>([]);
  const [error, setError] = useState(''), [graphError, setGraphError] = useState(''), [checking, setChecking] = useState(false), [moved, setMoved] = useState(false), [status, setStatus] = useState('');
  const more = useDetails(saved);
  const timer = useRef(0), latest = useRef(0), own = useRef<HTMLElement>(null);
  const product = draft === null ? saved : { ...saved, target: draft }, now = answer(product), paired = saved.shops.length > 0, places = codesOf(saved).map(shopOf).join(' and ');
  useEffect(() => {
    const controller = new AbortController();
    // Both come together, so the graph never shows one shop first and then jumps.
    Promise.all([history(saved.id, controller.signal), paired ? read(saved.id, controller.signal) : []]).then(([next, each]) => { setPoints(next); setLines(each); setGraphError(''); }).catch((failure: unknown) => { if (!controller.signal.aborted) setGraphError(message(failure)); });
    return () => controller.abort();
    // A new check adds a point, so the graph is read again. The demo's history never changes.
  }, [history, read, saved.id, paired, checksOf(saved)]);
  const pending = useRef<(() => void) | null>(null);
  useEffect(() => () => { window.clearTimeout(timer.current); pending.current?.(); }, []);
  /** The handle moves at once. It is saved when it has rested for a moment, or when the page is left. */
  function aim(value: number | null, before: number | null = saved.target) {
    const turn = ++latest.current;
    setDraft(value); setMoved(true); setError(''); setStatus('');
    window.clearTimeout(timer.current);
    const save = async () => {
      pending.current = null;
      try { await change(saved.id, { target: money(value) }); if (turn === latest.current) { setUndo(value === before ? null : { value: before }); setStatus(value === null ? 'Target removed.' : `Target saved: ${inr(value)}.`); } }
      catch (failure) { if (turn === latest.current) setError(message(failure)); }
      finally { if (turn === latest.current) setDraft(null); }
    };
    pending.current = () => void save();
    timer.current = window.setTimeout(() => void save(), 700);
  }
  function back() { const value = undo!.value; setUndo(null); aim(value, value); }
  async function look() {
    setChecking(true); setError(''); setStatus(unread ? 'Getting its photo, name and price. This usually takes a few seconds.' : `Checking the price on ${places}. This can take a minute.`);
    const longer = window.setTimeout(() => { if (unread) setStatus(`${places} needs longer than usual. This can take a minute.`); }, 12_000);
    const slow = window.setTimeout(() => setStatus('The shop is slow to answer. This can take a few more minutes. You can leave this page, and the price is saved when it comes.'), 60_000);
    try { const next = await check(saved.id); setStatus(next.price !== null && next.available ? `Checked. It is ${inr(next.price)}${atShop(next)}.` : `Checked. It is sold out${paired ? ' at both shops' : ''}.`); }
    catch (failure) { setStatus(''); setError(message(failure)); }
    finally { window.clearTimeout(longer); window.clearTimeout(slow); setChecking(false); }
  }
  // A product nobody has checked yet gets its first price straight away, not at the next round.
  const unread = !demo && saved.checked_at === null && saved.failed_checks === 0;
  useEffect(() => {
    if (!unread || started.has(saved.id)) return;
    started.add(saved.id);
    void look();
    // Only the arrival on an unread product matters here.
  }, [unread, saved.id]);
  // Its photo without the background is ready a few minutes after that first check. The page asks for it, and stops when it does not come.
  const cutting = started.has(saved.id) && saved.image_url !== null && saved.cutout === null;
  useEffect(() => {
    if (!cutting) return;
    let left = 100;
    const timer = window.setInterval(() => { if (left-- > 0) { if (document.visibilityState === 'visible') reload(); } else window.clearInterval(timer); }, 6_000);
    return () => window.clearInterval(timer);
  }, [cutting, reload]);
  const bare = product.price === null, traced = bare && points?.some(point => point.price !== null);
  return <><Field tone={now.tone} as="div" className={'one' + (bare && !traced ? ' one-bare' : '') + (moved ? ' moved' : '') + (checking ? ' one-checking' : '')}>
      <Header demo={demo} current="products" />
      <main id="main" className="one-main">
        <div className="one-title"><div className="one-ways"><a className="back" href={base}>All products</a><button className="back text-button" onClick={() => { own.current?.scrollIntoView({ behavior: calm() ? 'instant' : 'smooth', block: 'start' }); own.current?.querySelector('h2')?.focus({ preventScroll: true }); }}>Your settings</button></div><h1 tabIndex={-1}>{shortName(product)}</h1></div>
        <p className="one-answer" aria-live="polite"><AnswerWords product={product} /></p>
        <div className="one-photo" data-answer={now.tone} style={{ transform: lift(product) }} {...lean}><Photo product={product} whole={!demo} cut={product.cutout} /></div>
        <p className="one-detail">{now.detail}{paired && ' ' + verdict(product.shops).short}</p>
        <div className="one-stage">{traced ? <Trace points={points!} /> : <Stage product={product} saved={saved.target} points={points ?? (graphError ? [] : null)} onTarget={value => aim(value)} sample={sample} />}</div>
        <div className="one-tools"><TargetAmount target={product.target} onTarget={value => aim(value)} />
          <div className="actions"><a className="button" href={product.url} target="_blank" rel="noreferrer">Open on {shopOf(product.asin)}</a>{!demo && <button className="button button-line" disabled={checking} onClick={() => void look()}>{checking ? 'Checking…' : 'Check now'}</button>}</div>
          <div className="one-status">{error ? <Notice tone="error">{error}</Notice> : <p role="status">{status || (product.checked_at === null ? product.wrong_link ? 'Open it, choose the product you want, and add the link of that page. This one is no longer checked by itself.' : product.failed_checks ? 'The last try didn’t work.' : 'Not checked yet.' : sample ? `Price read on ${demoDate}.` : `Checked ${ago(product.checked_at)}.${product.failed_checks ? ' The last try didn’t work, so this may be a little old.' : ''}${saved.stopped ? ' Automatic checks have stopped.' : ''}`)}{!status && graphError && points === null && ' The price history didn’t load. Reload the page to try again.'}{undo && !error && <> <button className="text-button" onClick={back}>Undo</button></>}</p>}</div></div>
      </main>
      {bare && !traced && <Ground line={product.checked_at === null ? 'draw' : 'cut'} />}
    </Field>
    {saved.stopped && !saved.wrong_link && <section className="nudge"><p><strong>This price is no longer checked by itself.</strong> No message can reach you, so checks stopped after 7 days. Connect Telegram or turn on email, and they start again.</p><a className="button" href="#/settings">Open Settings</a></section>}
    {(paired || !demo && saved.checked_at !== null) && <Compare product={saved} lines={lines} fixed={demo} sample={sample} />}
    {more?.found && <GoodPriceSection product={product} found={more.found} onTarget={value => aim(value)} />}
    {(points === null || points.length > 1) && <section className="past wrap"><h2>Price history</h2>{points ? <PriceGraph points={points} lines={paired ? lines : []} target={product.target} name={shortName(product)} sample={sample} /> : graphError ? <Notice tone="error">{graphError}</Notice> : <p role="status">Loading the history…</p>}{sample && <p className="small">This history is a sample.</p>}</section>}
    <section className="own wrap" ref={own}><h2 tabIndex={-1}>Your settings</h2><div className="own-parts">{!demo && product.price !== null && <Buy product={product} />}<Pin key={codesOf(product).join()} product={product} /><Messages product={product} />{!demo && <Share product={product} />}</div>
      <div className="own-end">{product.target !== null && <button className="text-button" onClick={() => aim(null)}>Remove the target</button>}<Remove product={product} /></div></section>
    {more?.found ? <FullDetails whole={!demo} product={product} found={more.found} /> : more?.error && <section className="full wrap"><Notice tone="error">{more.error}</Notice></section>}
    <Footer />
  </>;
}
export function ProductPage({ id }: { id: string }) {
  const { list, error, demo, base, reload } = useStore();
  const product = list?.items.find(item => item.id === id), title = product ? shortName(product) : 'Product';
  // Two open tabs can be told apart.
  useEffect(() => { document.title = title + ' | BuyYet'; }, [title]);
  if (product) return <Open key={id} product={product} />;
  const head = <Header current="products" demo={demo} />;
  if (!list && !error) return <Waiting words="Loading the product." head={head} />;
  return <Scene title={error ? 'No answer.' : 'Not on your list.'} words={error ? <span role="alert">{error}</span> : demo ? 'This product is not in the demo.' : 'This product was removed, or it belongs to another account.'} tone="none" line="cut" head={head}><div className="actions">{error && <button className="button" onClick={reload}>Try again</button>}<a className={'button' + (error ? ' button-line' : '')} href={base}>All products</a></div></Scene>;
}
