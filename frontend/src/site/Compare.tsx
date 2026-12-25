import { useEffect, useRef, useState, type FormEvent } from 'react';
import { pinChecked, shopOf, type AtShop, type Line, type Match, type Product } from '../lib/tracker';
import { ago, inr, shortName } from './answer';
import { onSale, otherShop, searchAt, usually, verdict } from './two-shops';
import { Notice, Photo } from './parts';
import { message, useStore } from './source';
import './compare.css';

const stock = ({ price, available, checked_at }: Pick<AtShop, 'price' | 'available' | 'checked_at'>) => checked_at === null ? 'No price yet' : price !== null && available !== false ? inr(price) : 'Sold out';

/** One product of a pair, so that a person can see whether they are the same. */
function Side({ shop, asin, url, name, image_url, price, chosen }: { shop: string; asin: string; url: string; name: string | null; image_url: string | null; price: string; chosen: [string, string][] }) {
  return <li className="match-side"><h3>{shop}</h3><Photo product={{ id: asin, asin, name, image_url }} morph={false} /><p className="match-name">{name ?? 'It has no name in the shop.'}</p>
    {chosen.map(([what, value]) => <p key={what}>{what}: {value}</p>)}<p className="match-price">{price}</p><a href={url} target="_blank" rel="noreferrer">Look at it on {shop}</a></li>;
}
function Find({ product }: { product: Product }) {
  const { match, join } = useStore(), [link, setLink] = useState(''), [found, setFound] = useState<Match | null>(null), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  const title = useRef<HTMLHeadingElement>(null), field = useRef<HTMLInputElement>(null), here = shopOf(product.asin), there = otherShop(product.asin), name = shortName(product);
  useEffect(() => { if (found) title.current?.focus(); }, [found]);
  async function look(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true); setError('');
    try { setFound(await match(product.id, link.trim())); } catch (failure) { setError(message(failure)); } finally { setBusy(false); }
  }
  async function same() {
    setBusy(true); setError('');
    try { await join(product.id, found!.asin); } catch (failure) { setError(message(failure)); setBusy(false); }
  }
  function other() { setFound(null); setLink(''); setError(''); requestAnimationFrame(() => field.current?.focus()); }
  if (found) return <section className="compare wrap" aria-labelledby="compare-title"><h2 id="compare-title" ref={title} tabIndex={-1}>Is this the same product?</h2>
    <ul className="match"><Side shop={here} asin={product.asin} url={product.url} name={product.name} image_url={product.image_url} price={stock(product)} chosen={[]} /><Side shop={shopOf(found.asin)} {...found} price={stock({ ...found, checked_at: '' })} /></ul>
    {found.doubts.length > 0 ? <div className="match-doubts" role="note"><p><strong>These may be two different products.</strong></p><ul>{found.doubts.map(doubt => <li key={doubt}>{doubt}</li>)}</ul></div>
      : <p className="match-look">Look at the size, the colour and how many are in the pack.</p>}
    {found.followed && <p>You already watch the one from {there} by itself. Together they are one product, which frees a place on your list.</p>}
    <div className="actions"><button className={'button' + (found.doubts.length ? ' button-line' : '')} disabled={busy} onClick={() => void same()}>{busy ? 'One moment…' : 'Yes, compare them'}</button><button className={'button' + (found.doubts.length ? '' : ' button-line')} disabled={busy} onClick={other}>No, try another link</button></div>
    {error && <Notice tone="error">{error}</Notice>}</section>;
  return <section className="compare compare-ask wrap" aria-labelledby="compare-title"><div><h2 id="compare-title">Is it cheaper on {there}?</h2><p>Paste the link of the same product there. Then you see both prices, and one target counts for both.</p></div>
    <form onSubmit={event => void look(event)} aria-busy={busy}><label>{there} link<input ref={field} required maxLength={2048} value={link} onChange={event => { setLink(event.target.value); setError(''); }} autoCapitalize="none" autoComplete="off" spellCheck={false} placeholder="Paste it here" /></label>
      <div className="compare-go"><button className="button" disabled={busy}>{busy ? 'Looking…' : 'Look it up'}</button><a href={searchAt(there, name)} target="_blank" rel="noreferrer">Search for it on {there}</a></div>
      <p role="status" className="small">{busy ? 'Reading the product. This can take a minute.' : 'It doesn’t take another place on your list.'}</p>{error && <Notice tone="error">{error}</Notice>}</form></section>;
}
function Leave({ product, shop }: { product: Product; shop: AtShop }) {
  const { leave } = useStore(), [sure, setSure] = useState<boolean | null>(null), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  const name = shopOf(shop.asin), kept = product.shops.find(one => one.asin !== shop.asin)!;
  async function go() { setBusy(true); setError(''); try { await leave(product.id, shop.asin); } catch (failure) { setError(message(failure)); setBusy(false); } }
  if (!sure) return <button className="text-button" autoFocus={sure === false} onClick={() => setSure(true)}>Stop following it here</button>;
  return <div className="at-leave"><p>Stop following it on {name}? {shopOf(kept.asin)} stays, with your target.{product.pin && !pinChecked(kept.asin) && ` Your PIN code goes, because it only works for ${name}.`}</p><div className="actions"><button className="button" disabled={busy} onClick={() => void go()}>Yes, stop</button><button className="button button-line" autoFocus onClick={() => setSure(false)}>Keep both</button></div>{error && <Notice tone="error">{error}</Notice>}</div>;
}
function Shop({ product, shop, best, fixed }: { product: Product; shop: AtShop; best: boolean; fixed: boolean }) {
  const name = shopOf(shop.asin);
  return <li className="at" data-best={best || undefined}><h3>{name}{best && <span>{product.shops.every(onSale) ? 'Cheaper now' : 'In stock'}</span>}</h3><p className={'at-price' + (onSale(shop) ? '' : ' at-none')}>{stock(shop)}</p>
    <p className="at-read">{shop.checked_at === null ? 'It is read with the next check.' : `Read ${ago(shop.checked_at)}.`}{shop.failed_checks > 0 && ' The last try didn’t work.'}</p>{shop.chosen.map(([what, value]) => <p key={what}>{what}: {value}</p>)}
    <a className={'button' + (best ? '' : ' button-line')} href={shop.url} target="_blank" rel="noreferrer">Open on {name}</a>
    {!fixed && <Leave product={product} shop={shop} />}</li>;
}
/** Both prices of a product that is followed at two shops. */
function Both({ product, lines, fixed, sample, fresh }: { product: Product; lines: Line[]; fixed: boolean; sample: boolean; fresh: boolean }) {
  const { words, detail, best } = verdict(product.shops), before = usually(lines), title = useRef<HTMLHeadingElement>(null), limited = product.shops.find(shop => !pinChecked(shop.asin));
  // Just joined: the answer is what the person was waiting for.
  useEffect(() => { if (fresh) title.current?.focus(); }, [fresh]);
  return <section className={'compare wrap' + (fresh ? ' compare-new' : '')} aria-labelledby="compare-title"><h2 id="compare-title" ref={title} tabIndex={-1}>{product.shops.map(shop => shopOf(shop.asin)).join(' or ')}?</h2>
    <p className="worth-words">{words}</p><div className="worth-detail"><p>{detail}</p>{before && <p>{before}{sample && ' That history is a sample.'}</p>}</div>
    <ul className="both">{product.shops.map(shop => <Shop key={shop.asin} product={product} shop={shop} best={shop.asin === best} fixed={fixed} />)}</ul>
    <p className="small">Delivery charges, coupons and bank offers are not included.{product.pin && limited && ` Your PIN code is only checked at ${product.shops.filter(shop => pinChecked(shop.asin)).map(shop => shopOf(shop.asin)).join()}.`}</p></section>;
}
/** `fixed` shows the two shops without a way to change them: on public pages and in the demo. */
export function Compare({ product, lines, fixed = false, sample = false }: { product: Product; lines: Line[]; fixed?: boolean; sample?: boolean }) {
  const paired = product.shops.length > 1, [began] = useState(paired);
  return paired ? <Both product={product} lines={lines} fixed={fixed} sample={sample} fresh={!began} /> : <Find product={product} />;
}
