import { useState, type FormEvent } from 'react';
import { flushSync } from 'react-dom';
import { inr, readAmount, summary } from './answer';
import { demoDate } from './demo-data';
import { Header } from './Frame';
import { orders, savedOrder, saveOrder, type Order } from './list';
import { calm, Field, Notice } from './parts';
import { message, useStore } from './source';
import { Strips } from './Strips';

function AddProduct({ first }: { first: boolean }) {
  const { add } = useStore();
  const [link, setLink] = useState(''), [target, setTarget] = useState(''), [pin, setPin] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    const amount = target.trim() ? readAmount(target) : null;
    if (target.trim() && amount === null) { setError('Write the target as an amount, such as 4099.'); return; }
    if (pin && !/^[1-9]\d{5}$/.test(pin)) { setError('A PIN code has six digits and does not start with 0.'); return; }
    setBusy(true); setError('');
    try {
      const saved = await add(link.trim(), { target: amount === null ? null : String(amount), pin: pin || null });
      window.location.hash = '#/products/' + saved.id;
    } catch (failure) { setError(message(failure)); setBusy(false); }
  }
  return <form className="add" onSubmit={event => void submit(event)} aria-busy={busy}><h2>{first ? 'What do you want to buy?' : 'Add a product'}</h2>
    <label className="add-link">Amazon.in link or product code<input required maxLength={2048} value={link} onChange={event => setLink(event.target.value)} autoCapitalize="none" autoComplete="off" spellCheck={false} placeholder="https://www.amazon.in/dp/..." /></label>
    <label>Target price<input inputMode="decimal" value={target} onChange={event => setTarget(event.target.value)} autoComplete="off" maxLength={16} placeholder="₹" /></label>
    <label>PIN code, if you like<input inputMode="numeric" value={pin} onChange={event => setPin(event.target.value.replace(/\D/g, ''))} autoComplete="postal-code" maxLength={6} /></label>
    <button className="button" disabled={busy}>{busy ? 'Adding…' : 'Watch it'}</button>{error && <Notice tone="error">{error}</Notice>}</form>;
}
export function Products() {
  const { demo, base, list, error, reload, history } = useStore(), [order, setOrder] = useState(savedOrder);
  function arrange(next: Order) {
    const show = () => flushSync(() => setOrder(next));
    saveOrder(next);
    // The photos travel to their new rows, the same way they travel to the product page.
    if (document.startViewTransition && !calm()) document.startViewTransition(show).ready.catch(() => { /* Another change took over. */ }); else show();
  }
  if (!list) return <Field tone="none" as="div" className="wall"><Header current="products" demo={demo} /><main id="main" className="wall-main"><h1 tabIndex={-1} className="headline">{error ? 'No answer.' : 'Looking.'}</h1>{error ? <><Notice tone="error">{error}</Notice><button className="button" onClick={reload}>Try again</button></> : <p role="status">Loading your products…</p>}</main></Field>;
  const { items, capacity, telegram_linked, email_alerts } = list, total = summary(items);
  const waiting = items.filter(item => item.price !== null && item.target !== null && item.available && item.price > item.target), apart = waiting.reduce((sum, item) => sum + item.price! - item.target!, 0);
  return <><div className="board">
      <Header current="products" demo={demo} />
      <main id="main" className="board-main"><h1 tabIndex={-1} className="headline">{items.length ? total.words : 'Start with one thing.'}</h1>
        {items.length > 0 && <p>{waiting.length ? `${waiting.length === 1 ? 'One product is' : (['', '', 'Two', 'Three', 'Four', 'Five'][waiting.length] ?? waiting.length) + ' products are'} still ${inr(apart)} above target${waiting.length > 1 ? ' in total' : ''}.` : 'Prices are checked about every six hours.'}{demo && ' Demo with sample targets.'}</p>}</main>
    </div>
    {error && <div className="wrap"><Notice tone="error">{error} The list below may be out of date.</Notice></div>}
    {items.length > 1 && <div className="sort wrap"><span id="sort-by">Sort by</span><div className="choices" role="group" aria-labelledby="sort-by">{orders.map(({ id, name }) => <button key={id} type="button" aria-pressed={order === id} onClick={() => arrange(id)}>{name}</button>)}</div></div>}
    {items.length > 0 && <Strips products={items} order={order} sample={demo} history={history} href={item => `${base}/${item.id}`} />}
    {demo ? <section className="after wrap"><div><h2>This is a demo.</h2><p>The names, photos and prices were read from Amazon.in on {demoDate}. The targets, PIN codes and price history are samples. Nothing you change here is saved.</p></div><div className="actions"><a className="button" href="#/register">Create a free account</a><button className="button button-line" onClick={reload}>Reset the demo</button></div></section>
      : <>{!telegram_linked && !email_alerts && items.length > 0 && <section className="nudge"><p><strong>You will not get any messages yet.</strong> Connect Telegram or turn on email once, and every product can reach you.</p><a className="button" href="#/settings">Open Settings</a></section>}
        <section className="after wrap">{items.length < capacity ? <AddProduct first={!items.length} /> : <div><h2>Your list is full.</h2><p>You can watch {capacity} products. Remove one to make room.</p></div>}</section></>}
  </>;
}
