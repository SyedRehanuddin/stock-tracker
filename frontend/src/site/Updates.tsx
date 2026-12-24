import { useEffect, useState } from 'react';
import type { Update } from '../lib/tracker';
import { shortName } from './answer';
import { dayName, sentence } from './changes';
import { PlainPage } from './Frame';
import { Notice } from './parts';
import { message, useStore } from './source';
import './details.css';

const clock = (value: string) => new Intl.DateTimeFormat('en-IN', { hour: 'numeric', minute: '2-digit' }).format(new Date(value));
const filters = { all: 'Everything', prices: 'Prices and stock', messages: 'Messages' };
type Filter = keyof typeof filters;
const fits = (filter: Filter, { kind }: Update) => filter === 'all' || (filter === 'messages') === (kind === 'alert') && kind !== 'seller';

export function Updates() {
  const { demo, base, updates, list } = useStore(), [rows, setRows] = useState<Update[] | null>(null), [error, setError] = useState(''), [filter, setFilter] = useState<Filter>('all');
  useEffect(() => {
    const controller = new AbortController();
    updates(controller.signal).then(next => { setRows(next); setError(''); }).catch((failure: unknown) => { if (!controller.signal.aborted) setError(message(failure)); });
    return () => controller.abort();
    // The product list is read again every few minutes and after a check, and then this is too.
  }, [updates, list]);
  const days = new Map<string, Update[]>();
  for (const row of rows ?? []) if (fits(filter, row)) { const name = dayName(row.at); days.set(name, [...days.get(name) ?? [], row]); }
  return <PlainPage demo={demo} current="updates"><h1 tabIndex={-1} className="headline">What changed.</h1>
    {error && <Notice tone="error">{error}</Notice>}
    {!rows && !error && <p role="status">Loading…</p>}
    {rows && rows.length === 0 && <p className="news-none">Nothing has changed since you added your products. Prices are read four times a day, and every change appears here.</p>}
    {rows && rows.length > 0 && <><div className="choices" role="group" aria-label="Show">{(Object.keys(filters) as Filter[]).map(name => <button key={name} aria-pressed={filter === name} onClick={() => setFilter(name)}>{filters[name]}</button>)}</div>
      {days.size === 0 && <p className="news-none">Nothing of this kind yet.</p>}
      {[...days].map(([name, some]) => <section className="news" key={name}><h2>{name}</h2><ul>{some.map((row, index) => <li key={row.at + row.kind + index}>
        <time dateTime={row.at}>{clock(row.at)}</time><div><strong>{sentence(row)}</strong><span>{row.product_id ? <a href={`${base}/${row.product_id}`}>{shortName({ name: row.name, asin: '' })}</a> : row.name ?? 'A product you removed'}</span></div></li>)}</ul></section>)}</>}
    {demo && <p className="small">These changes are a sample.</p>}
  </PlainPage>;
}
