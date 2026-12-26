import { useEffect, useState, type FormEvent } from 'react';
import { shopOf, type AtShop, type Product, type Purchase } from '../lib/tracker';
import { plain, readAmount, shortName, inr } from './answer';
import { boughtOn, headline, now, onTheDay } from './bought-words';
import { Footer, Header, Scene, Waiting } from './Frame';
import { Notice, Photo } from './parts';
import { message, useStore } from './source';
import './bought.css';

function PaidForm({ start, save, words, stop, shops = [] }: { start: number; shops?: AtShop[]; save: (paid: string, asin?: string) => Promise<void>; words: string; stop: () => void }) {
  const [text, setText] = useState(plain(start)), [at, setAt] = useState(shops.find(shop => shop.price === start)?.asin), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    const paid = readAmount(text);
    if (busy) return;
    if (paid === null) { setError('Write what you paid as an amount, such as 4099.'); return; }
    setBusy(true); setError('');
    try { await save(String(paid), at); } catch (failure) { setError(message(failure)); setBusy(false); }
  }
  function choose({ asin, price }: AtShop) { setAt(asin); setError(''); if (price !== null) setText(plain(price)); }
  return <form className="paid-form" onSubmit={event => void submit(event)}>{shops.length > 1 && <fieldset className="paid-shops"><legend>Where did you buy it?</legend>{shops.map(shop => <label key={shop.asin}><input type="radio" name="shop" checked={at === shop.asin} onChange={() => choose(shop)} />{shopOf(shop.asin)}</label>)}</fieldset>}<label>What did you pay?<input autoFocus inputMode="decimal" autoComplete="off" maxLength={16} value={text} onFocus={event => event.target.select()} onChange={event => { setText(event.target.value); setError(''); }} /></label>
    <div className="actions"><button className="button" disabled={busy}>{busy ? 'Saving…' : words}</button><button type="button" className="button button-line" onClick={stop}>Not now</button></div>{error && <Notice tone="error">{error}</Notice>}</form>;
}
/** On the product page: it leaves the list, and its price is remembered. */
export function Buy({ product }: { product: Product }) {
  const { buy } = useStore(), [open, setOpen] = useState(false);
  return <div className="buy"><h3>Did you buy it?</h3>
    {open ? <PaidForm start={product.price!} shops={product.shops} words="I bought it" stop={() => setOpen(false)} save={async (paid, asin) => { await buy(product.id, paid, asin); window.location.hash = '#/bought'; }} />
      : <><p>Save what you paid. The product leaves your list, and if it gets clearly cheaper in the next 10 days, you get a message.</p><button className="button button-line" onClick={() => setOpen(true)}>I bought it</button></>}</div>;
}
/** Shown on the products page once something was bought. */
export function BoughtLink() {
  const { bought } = useStore(), [count, setCount] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    bought(controller.signal).then(list => setCount(list.length)).catch(() => { /* The list itself matters more. The page says what is wrong when it is opened. */ });
    return () => controller.abort();
  }, [bought]);
  return count > 0 ? <a className="bought-link" href="#/bought">What you bought ({count})</a> : null;
}
function Row({ item, changed, gone }: { item: Purchase; changed: (next: Purchase) => void; gone: () => void }) {
  const { correct, forget, add } = useStore(), [open, setOpen] = useState<'paid' | 'remove' | null>(null), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  const name = shortName(item), later = now(item);
  async function go(work: () => Promise<void>) { setBusy(true); setError(''); try { await work(); } catch (failure) { setError(message(failure)); } finally { setBusy(false); } }
  return <li><div className="bought-photo" data-tone={item.usual !== null && item.paid < item.usual ? 'buy' : 'none'}><Photo product={item} whole cut={item.cutout} /></div>
    <div className="bought-words"><h2>{name}</h2><p className="bought-paid"><b>{inr(item.paid)}</b> {onTheDay(item)}</p><p>{boughtOn(item.bought_at)}. {later}</p>
      {open === 'paid' ? <PaidForm start={item.paid} words="Save" stop={() => setOpen(null)} save={async paid => { changed(await correct(item.id, paid)); setOpen(null); }} />
        : open === 'remove' ? <div className="actions"><button className="button" disabled={busy} onClick={() => void go(async () => { await forget(item.id); gone(); })}>Yes, remove it</button><button className="button button-line" autoFocus onClick={() => setOpen(null)}>Keep it</button></div>
          : <div className="bought-tools"><a href={item.url} target="_blank" rel="noreferrer">Open on {shopOf(item.asin)}</a><button className="text-button" onClick={() => setOpen('paid')}>Correct the price</button><button className="text-button" disabled={busy} onClick={() => void go(async () => { window.location.hash = '#/products/' + (await add(item.url, {})).id; })}>Watch it again</button><button className="text-button" aria-label={`Remove ${name}`} onClick={() => setOpen('remove')}>Remove</button></div>}
      {error && <Notice tone="error">{error}</Notice>}</div></li>;
}
export function Bought() {
  const { bought } = useStore(), [list, setList] = useState<Purchase[] | null>(null), [error, setError] = useState(''), [round, setRound] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    bought(controller.signal).then(next => { setList(next); setError(''); }).catch((failure: unknown) => { if (!controller.signal.aborted) setError(message(failure)); });
    return () => controller.abort();
  }, [bought, round]);
  const head = <Header current="products" />;
  if (!list) return error ? <Scene title="No answer." words={<span role="alert">{error}</span>} tone="none" line="cut" head={head}><div className="actions"><button className="button" onClick={() => setRound(n => n + 1)}>Try again</button></div></Scene> : <Waiting words="Loading what you bought." head={head} />;
  if (!list.length) return <Scene title="Nothing bought yet." words="When you buy something you were watching, open it and press “I bought it”. Then this page shows how good the price was." tone="none" line="open" head={head}><div className="actions"><a className="button" href="#/products">My products</a></div></Scene>;
  const compared = list.filter(item => item.usual !== null).length;
  return <><div className="board">{head}<main id="main" className="board-main"><h1 tabIndex={-1} className="headline">{headline(list)}</h1><p>{compared ? `Compared with the usual price in our own checks.${compared < list.length ? ` ${list.length - compared === 1 ? 'One of your products was' : `${list.length - compared} of your products were`} watched too briefly to know it.` : ''}` : 'The usual price is known after two weeks of checks, so products you watch longer can be compared.'}</p></main></div>
    <section className="wrap bought"><ul>{list.map(item => <Row key={item.id} item={item} changed={next => setList(old => old && old.map(row => row.id === next.id ? next : row))} gone={() => setList(old => old && old.filter(row => row.id !== item.id))} />)}</ul><p><a href="#/products">Back to my products</a></p></section><Footer /></>;
}
