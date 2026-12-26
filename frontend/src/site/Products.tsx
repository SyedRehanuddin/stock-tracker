import { useEffect, useRef, useState, type FormEvent } from 'react';
import { flushSync } from 'react-dom';
import { answer, byCloseness, inr, readAmount, shortName, summary } from './answer';
import { demoDate, demoProducts } from './demo-data';
import { Footer, Header, Scene, useMember, Waiting } from './Frame';
import { orders, savedOrder, saveOrder, type Order } from './list';
import { BoughtLink } from './Bought';
import { calm, Notice, Photo } from './parts';
import { message, useStore } from './source';
import { doneSharing, firstLook, takeShared } from './share-in';
import { Strips } from './Strips';

function AddProduct({ first }: { first: boolean }) {
  const { add } = useStore();
  const [link, setLink] = useState(takeShared), [target, setTarget] = useState(''), [pin, setPin] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  const form = useRef<HTMLFormElement>(null), price = useRef<HTMLInputElement>(null);
  // Shared from another app: the link is in place, so the next thing to write is the price.
  useEffect(() => { if (takeShared()) { form.current?.scrollIntoView({ block: 'center' }); price.current?.focus({ preventScroll: true }); } }, []);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    const amount = target.trim() ? readAmount(target) : null;
    if (target.trim() && amount === null) { setError('Write the target as an amount, such as 4099.'); return; }
    if (pin && !/^[1-9]\d{5}$/.test(pin)) { setError('A PIN code has six digits and doesn’t start with 0.'); return; }
    setBusy(true); setError('');
    try {
      const saved = await add(link.trim(), { target: amount === null ? null : String(amount), pin: pin || null });
      doneSharing();
      window.location.hash = '#/products/' + saved.id;
    } catch (failure) { setError(message(failure)); setBusy(false); }
  }
  return <form ref={form} className={first ? 'door-form' : 'add'} onSubmit={event => void submit(event)} aria-busy={busy} aria-label="Add a product">{!first && <h2>Add a product</h2>}
    <label className="add-link">Amazon.in or Flipkart link<input required maxLength={2048} value={link} onChange={event => setLink(event.target.value)} autoCapitalize="none" autoComplete="off" spellCheck={false} placeholder="Paste it here" /></label>
    {first && <div className="tries"><p className="small">No link ready? Start with one of these.</p>{demoProducts.filter(item => ['headphones', 'speaker', 'keyboard'].includes(item.id)).map(item => <button key={item.id} type="button" onClick={() => { setLink(item.url); setError(''); }}><Photo product={item} morph={false} /><span>{item.name}</span></button>)}</div>}
    <label>Target price<input ref={price} inputMode="decimal" value={target} onChange={event => setTarget(event.target.value)} autoComplete="off" maxLength={16} placeholder="₹" /></label>
    <label>PIN code (optional)<input inputMode="numeric" value={pin} onChange={event => setPin(event.target.value.replace(/\D/g, ''))} autoComplete="postal-code" maxLength={6} /></label>
    <button className="button" disabled={busy}>{busy ? 'Adding…' : 'Watch it'}</button>{error && <Notice tone="error">{error}</Notice>}</form>;
}
/** Stands where the form would be. A product shared from another app is answered here, and its link waits for a free place. */
function FullList({ capacity }: { capacity: number }) {
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => { if (firstLook()) { title.current?.scrollIntoView({ block: 'center' }); title.current?.focus({ preventScroll: true }); } }, []);
  return <div><h2 ref={title} tabIndex={-1}>Your list is full.</h2>{takeShared() ? <p>So the product you shared wasn’t added. Remove one of your {capacity} products, or say that you bought it. The link will be waiting here.</p>
    : <p>You can watch {capacity} products. Remove one to make room, or say that you bought it.</p>}</div>;
}
/** The form stands under the list. This leads to it, with the cursor in the first field. */
function toForm() {
  const field = document.querySelector<HTMLInputElement>('.add input');
  field?.scrollIntoView({ behavior: calm() ? 'instant' : 'smooth', block: 'center' }); field?.focus({ preventScroll: true });
}
export function Products() {
  const member = useMember(), { demo, sample, base, list, error, reload, history } = useStore(), [order, setOrder] = useState(savedOrder);
  function arrange(next: Order) {
    const show = () => flushSync(() => setOrder(next));
    saveOrder(next);
    // The cards travel to their new rows, each in one piece.
    if (!document.startViewTransition || calm()) { show(); return; }
    const page = document.documentElement; page.classList.add('sorting');
    const move = document.startViewTransition(show);
    move.ready.catch(() => { /* Another change took over. */ }); void move.finished.finally(() => page.classList.remove('sorting'));
  }
  const head = <Header current="products" demo={demo} />;
  if (!list) return error ? <Scene title="No answer." words={<span role="alert">{error}</span>} tone="none" line="cut" head={head}><div className="actions"><button className="button" onClick={reload}>Try again</button></div></Scene> : <Waiting words="Loading your products." head={head} />;
  const { items, capacity, telegram_linked, email_alerts } = list, total = summary(items), stopped = items.filter(item => item.stopped).length;
  const waiting = items.filter(item => ['near', 'wait'].includes(answer(item).tone)), next = [...waiting].sort(byCloseness)[0];
  if (!items.length && !demo) return <Scene title="What do you want to buy?" words="Paste a link and name your price. You’ll get a message when it’s time to buy." head={head} beside={<AddProduct first />}><BoughtLink />{error && <Notice tone="error">{error}</Notice>}</Scene>;
  if (!items.length) return <Scene title="Nothing left to watch." words="You removed every product. Reset the demo to get them back." tone="none" head={head}><div className="actions"><button className="button" onClick={reload}>Reset the demo</button>{member ? <a className="button button-line" href="#/products">Open my products</a> : <a className="button button-line" href="#/register">Create a free account</a>}</div></Scene>;
  return <><div className="board">
      {head}
      <main id="main" className="board-main"><h1 tabIndex={-1} className="headline">{total.words}</h1>
        <div className="board-line"><p>{next ? `${total.tone === 'buy' ? 'Next closest' : 'Closest'}: ${shortName(next)}. It is ${inr(next.price! - next.target!)} above your target.` : stopped ? 'You can still check a price yourself, on its page.' : 'Prices are checked two to four times a day.'}{demo && ' Demo with sample targets.'}</p>{!demo && <div className="actions">{items.length < capacity && <button className="button" onClick={toForm}>Add a product</button>}<BoughtLink /></div>}</div></main>
    </div>
    {error && <div className="wrap"><Notice tone="error">{error} The list below may be out of date.</Notice></div>}
    {!demo && !telegram_linked && !email_alerts && <section className="nudge">{stopped ? <p><strong>{stopped === items.length ? 'Your prices are no longer checked.' : 'Some prices are no longer checked.'}</strong> No message can reach you, so checks stop after 7 days. Connect Telegram or turn on email, and they start again.</p> : <p><strong>You won’t get any messages yet.</strong> Connect Telegram or turn on email, and you’ll hear about every product. Until then, a price is only checked for 7 days.</p>}<a className="button" href="#/settings">Open Settings</a></section>}
    {items.length > 1 && <div className="sort wrap"><span id="sort-by">Sort by</span><div className="choices" role="group" aria-labelledby="sort-by">{orders.map(({ id, name }) => <button key={id} type="button" aria-pressed={order === id} onClick={() => arrange(id)}>{name}</button>)}</div></div>}
    <Strips products={items} order={order} sample={sample} whole={!demo} history={history} href={item => `${base}/${item.id}`} />
    {demo ? <section className="after wrap"><div><h2>This is a demo.</h2><p>{sample ? `The names, photos and prices are from Amazon.in and Flipkart on ${demoDate}. The targets, PIN codes and price history are samples.` : 'The prices and their history are real, from the same tracker you would use. The targets are samples.'} Nothing you change here is saved.</p></div><div className="actions">{member ? <a className="button" href="#/products">Open my products</a> : <a className="button" href="#/register">Create a free account</a>}<button className="button button-line" onClick={reload}>Reset the demo</button></div></section>
      : <><section className="after wrap">{items.length < capacity ? <AddProduct first={false} /> : <FullList capacity={capacity} />}</section></>}
    <Footer />
  </>;
}
