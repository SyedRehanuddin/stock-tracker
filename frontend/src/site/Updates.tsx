import { useEffect, useState } from 'react';
import type { Product, Update } from '../lib/tracker';
import { answer, shortName } from './answer';
import { dayName, joined, sentence, type News } from './changes';
import { Header, PlainPage, Scene, Waiting } from './Frame';
import { Photo } from './parts';
import { message, useStore } from './source';
import './details.css';

const clock = (value: string) => new Intl.DateTimeFormat('en-IN', { hour: 'numeric', minute: '2-digit' }).format(new Date(value));
const filters = { all: 'Everything', prices: 'Prices and stock', messages: 'Messages' };
type Filter = keyof typeof filters;
const none = { all: ['Nothing here yet.', ''], prices: ['No price or stock changes yet.', 'Prices are checked two to four times a day, and every change shows up here.'], messages: ['No messages yet.', 'You get one when a product reaches your target or is back in stock.'] };
const fits = (filter: Filter, { kind }: Update) => filter === 'all' || (filter === 'messages') === (kind === 'alert') && kind !== 'seller';

/** The weekly summary is about all products, so it has a drawing of its own. */
const week = { id: '', asin: 'week', name: null, image_url: null, price: null, target: null, available: null, checked_at: null } as Product;
/** On the colour the product has on My products. */
const NewsPhoto = ({ product, whole }: { product?: Product; whole: boolean }) => <span className="news-photo" aria-hidden data-tone={product ? answer(product).tone : 'none'}><Photo product={product ?? { id: '', asin: '', name: null, image_url: null }} morph={false} whole={whole} cut={whole ? product?.cutout : null} /></span>;

export function Updates() {
  const { demo, sample, base, updates, list, reload } = useStore(), [rows, setRows] = useState<Update[] | null>(null), [error, setError] = useState(''), [filter, setFilter] = useState<Filter>('all');
  useEffect(() => {
    const controller = new AbortController();
    updates(controller.signal).then(next => { setRows(next); setError(''); }).catch((failure: unknown) => { if (!controller.signal.aborted) setError(message(failure)); });
    return () => controller.abort();
    // The product list is read again every few minutes and after a check, and then this is too.
  }, [updates, list]);
  const days = new Map<string, News[]>();
  for (const row of filter === 'all' ? joined(rows ?? []) : rows ?? []) if (fits(filter, row)) { const name = dayName(row.at); days.set(name, [...days.get(name) ?? [], row]); }
  // The demo has no changes until its products are there.
  const ready = rows && (list || !demo) ? rows : null, known = new Map(list?.items.map(item => [item.id, item]));
  const head = <Header current="updates" demo={demo} />;
  if (!ready) return error ? <Scene title="No answer." words={<span role="alert">{error}</span>} tone="none" line="cut" head={head}><div className="actions"><button className="button" onClick={reload}>Try again</button></div></Scene> : <Waiting words="Loading the latest changes." head={head} />;
  if (!ready.length) return <Scene title="Nothing new yet." words="No price has changed since you added your products. They are checked two to four times a day, and every change shows up here." tone="none" head={head}><div className="actions"><a className="button" href={base}>All products</a></div></Scene>;
  return <PlainPage demo={demo} current="updates" empty={days.size === 0}><div className="plain-head"><h1 tabIndex={-1} className="headline">What changed</h1>
    <div className="choices" role="group" aria-label="Show">{(Object.keys(filters) as Filter[]).map(name => <button key={name} aria-pressed={filter === name} onClick={() => setFilter(name)}>{filters[name]}</button>)}</div></div>
      {days.size === 0 && <section className="news-none"><h2>{none[filter][0]}</h2><p>{none[filter][1]}</p><div className="actions"><button className="button" onClick={() => setFilter('all')}>Show everything</button></div></section>}
      {[...days].map(([name, some]) => <section className="news" key={name}><h2>{name}</h2><ul>{some.map((row, index) => <li key={row.at + row.kind + index}>
        <NewsPhoto product={row.text === 'Your week' ? week : known.get(row.product_id ?? '')} whole={!demo} /><div><strong>{sentence(row)}</strong><span>{row.product_id ? <a href={`${base}/${row.product_id}`}>{shortName({ name: row.name, asin: '' })}</a> : row.name ?? 'A product you removed'}</span>{row.told && <span className="news-told">{sentence(row.told)}</span>}{!demo && (row.told ?? row).status === 'not-sent' && <a className="news-help" href="#/settings">Check that Telegram or email is still connected</a>}</div><time dateTime={row.at}>{clock(row.at)}</time></li>)}</ul></section>)}
    {sample && <p className="small">These changes are a sample.</p>}
  </PlainPage>;
}
