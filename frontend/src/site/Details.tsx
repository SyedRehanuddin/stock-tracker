import { useEffect, useState, type CSSProperties } from 'react';
import { checksOf, codesOf, shopOf, type Details as Found, type More, type Product } from '../lib/tracker';
import { ago, inr, plain, shortName, tidy, when } from './answer';
import { cutout } from './cutouts';
import { goodPrice, sides, waitFor } from './good-price';
import { Notice } from './parts';
import { message, useStore } from './source';
import './details.css';

/** Read once per check. null while loading; the rest of the page never waits for it. */
export function useDetails(product: Product) {
  const { details } = useStore(), [state, setState] = useState<{ id: string; found: Found | null; error: string } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    details(product.id, controller.signal).then(found => setState({ id: product.id, found, error: '' }))
      .catch((failure: unknown) => { if (!controller.signal.aborted) setState({ id: product.id, found: null, error: message(failure) }); });
    return () => controller.abort();
  }, [details, product.id, checksOf(product)]);
  return state?.id === product.id ? state : null;
}
export function GoodPriceSection({ product, found, onTarget }: { product: Product; found: Found; onTarget?: (value: number) => void }) {
  const good = found.good_price, wait = onTarget ? waitFor(product.target, good) : null, { words, detail, crossed } = goodPrice(product, good), { usual, lowest, highest } = good;
  const at = (value: number) => ({ '--at': Math.max(0, Math.min(100, (value - lowest!) / (highest! - lowest!) * 100)) }) as CSSProperties;
  return <section className="worth wrap"><h2>Is this a good price?</h2><p className="worth-words">{words}</p>
    <div className="worth-detail"><p>{detail}</p>{crossed && <p>{crossed}</p>}{wait && <><p>{wait.words}</p><button className="button button-line" onClick={() => onTarget!(wait.price)}>Make {inr(wait.price)} my target</button></>}</div>
    {good.kind === 'early' && <div className="worth-days"><progress max={good.days_needed} value={good.days} aria-label="Days of prices so far" /><p className="worth-ends"><span>Day {good.days}</span><span>Day {good.days_needed}: the answer</span></p></div>}
    {usual !== null && lowest !== null && highest !== null && highest > lowest && <div className="worth-range">
      {product.price !== null && product.available && <p className="worth-at worth-now" style={at(product.price)}><b>{inr(product.price)}</b> {when(product)}</p>}
      <div className="worth-line" aria-hidden />
      <p className="worth-at worth-usual" style={at(usual)}><b>{inr(usual)}</b> usual</p>
      <p className="worth-ends"><span>{inr(lowest)} lowest</span><span>{inr(highest)} highest</span></p>
    </div>}
  </section>;
}
function Gallery({ photos, name, whole }: { photos: string[]; name: string; whole: boolean }) {
  const cut = (photo: string) => whole ? null : cutout(photo), [at, setAt] = useState(0), [broken, setBroken] = useState<string[]>([]);
  const shown = photos.filter(photo => !broken.includes(photo)), big = shown[Math.min(at, shown.length - 1)];
  const drop = (photo: string) => setBroken(old => [...old, photo]);
  if (!big) return null;
  return <div className="gallery"><div className="gallery-stand"><img className={cut(big) ? 'gallery-big free' : 'gallery-big'} key={big} src={cut(big) ?? big} alt={`${name}, photo ${shown.indexOf(big) + 1} of ${shown.length}`} referrerPolicy="no-referrer" decoding="async" onError={() => drop(big)} /></div>
    {shown.length > 1 && <ul className="gallery-small">{shown.map((photo, index) => <li key={photo}><button aria-pressed={photo === big} aria-label={`Photo ${index + 1}`} onClick={() => setAt(index)}><img className={cut(photo) ? 'free' : undefined} src={cut(photo) ?? photo.replace('._SL800_', '._SL160_')} alt="" loading="lazy" decoding="async" referrerPolicy="no-referrer" onError={() => drop(photo)} /></button></li>)}</ul>}
  </div>;
}
/** The heading of the page has a short name. This is the whole one, when it says more. */
function Whole({ product }: { product: Product }) { const name = product.name && tidy(product.name); return name && name !== shortName(product) ? <p className="full-name">{name}</p> : null; }
function Specs({ specs }: { specs: [string, string][] }) {
  const rows = (some: [string, string][]) => <dl className="facts">{some.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;
  return <div className="specs"><h2>Specifications</h2>{rows(specs.slice(0, 8))}{specs.length > 8 && <details className="more-of"><summary>{specs.length - 8} more</summary>{rows(specs.slice(8))}</details>}</div>;
}
function Buyers({ product, found: { stars, bought, rank, source } }: { product: Product; found: Found }) {
  const all = stars?.reduce((sum, count) => sum + count, 0) ?? 0;
  return <div className="buyers"><h2>Buyer ratings</h2>
    {product.rating !== null && <p className="buyers-rating"><b>{product.rating}</b> out of 5{product.ratings_count ? `, from ${plain(product.ratings_count)} people` : ''}</p>}
    {stars && all > 0 && <ul className="stars">{[5, 4, 3, 2, 1].map(star => { const part = Math.round(stars[star - 1] / all * 100); return <li key={star}><span>{star} star{star > 1 && 's'}</span><meter max={100} value={part} aria-label={`${star} star${star > 1 ? 's' : ''}`} /><span>{part}%</span></li>; })}</ul>}
    {bought !== null && <p>At least {plain(bought)} were bought in the last month.</p>}
    {rank && <p>It is number {plain(rank.place)} in {rank.name} on {shopOf(source || product.asin)}.</p>}
  </div>;
}
function Topics({ more: { topics, returned, at } }: { more: More }) {
  const groups = sides(topics);
  return <section className="topics wrap"><h2>What buyers say</h2>
    {returned && <p className="topics-back"><strong>Buyers often return this one.</strong> Amazon shows this warning on its page.</p>}
    {groups.length > 0 && <><div className="topics-sides">{groups.map(side => <div key={side.title}><h3>{side.title}</h3><ul>{side.topics.map(({ name, liked, disliked, about }) => <li key={name}><strong>{name.replace(/^Rgb\b/, 'RGB')}</strong><span>{plain(liked)} of {plain(liked + disliked)} like it</span>{about && <p>{about}</p>}</li>)}</ul></div>)}</div>
      <p className="small">Amazon’s own summary of its reviews, read {ago(at)}.</p></>}
  </section>;
}
function Shops({ more: { shops, at } }: { more: More }) {
  return <div className="shops"><h3>Price at each seller</h3><ul>{shops.map(({ name, price, rating, ratings }) => <li key={name}><span>{name}{rating !== null && ratings !== null && <small>{rating} out of 5 from {plain(ratings)} people</small>}</span><b>{inr(price)}</b></li>)}</ul><p className="small">Read {ago(at)}. Delivery can cost extra.</p></div>;
}
/** What was chosen on the shop's page, and the price it crosses out. With two shops, the section about them says it. */
function extras(product: Product, found: Found): [string, string][] {
  if (product.shops.length) return [];
  const rows: [string, string][] = [...found.chosen], { price, list_price } = product;
  if (found.size_unknown) rows.push(['Size', 'The one in your link. Flipkart doesn’t tell us which size that is.']);
  if (price !== null && list_price !== null && list_price > price && Math.round((1 - price / list_price) * 100) > 0 && !goodPrice(product, found.good_price).crossed) rows.push(['Crossed-out price', `${inr(list_price)}, so ${shopOf(product.asin)} shows ${Math.round((1 - price / list_price) * 100)}% off`]);
  return rows;
}
const Rows = ({ rows }: { rows: [string, string][] }) => rows.map(([term, value]) => <div key={term}><dt>{term}</dt><dd>{value}</dd></div>);
function Shop({ product, found }: { product: Product; found: Found }) {
  const { seller, sellers, checked_at, more, source } = found;
  // "Order within 10 hrs 44 mins" was true when the page was read, not when it is seen here.
  const delivery = found.delivery.map(text => text.replace(/\s*Order within [^.]*\.?/i, ''));
  return <div className="shop"><h2>Seller and delivery{product.shops.length > 0 && ` at ${shopOf(source)}`}</h2><dl className="facts">
    {seller && <div><dt>Seller</dt><dd>{seller}</dd></div>}
    {sellers !== null && sellers > 1 && <div><dt>Sellers with an offer</dt><dd>{plain(sellers)}</dd></div>}
    {delivery.length > 0 && <div><dt>Delivery</dt><dd>{delivery.map(text => <span className="shop-line" key={text}>{text}</span>)}</dd></div>}<Rows rows={extras(product, found)} />
  </dl>{delivery.length > 0 && <p className="small">Delivery is a general estimate{checked_at && ` read ${ago(checked_at)}`}. {shopOf(source || product.asin)} shows the date for your address.</p>}{more && more.shops.length > 1 && <Shops more={more} />}</div>;
}
function Option({ asin, name, current, price }: { asin: string; name: string; current: string; price: number | null }) {
  const { list, add, base } = useStore(), [state, setState] = useState<'idle' | 'busy' | string>('idle');
  const mine = list?.items.find(item => codesOf(item).includes(asin));
  async function watch() { setState('busy'); try { await add(asin, {}); setState('idle'); } catch (failure) { setState(message(failure)); } }
  return <li><span className="option-name">{name}</span>{price !== null && <span className="option-price">{inr(price)}</span>}{asin === current ? <span className="option-this">This one</span> : mine ? <a href={`${base}/${mine.id}`}>Open it</a>
    : <button className="button button-line" disabled={state === 'busy'} aria-label={`Watch ${name} too`} onClick={() => void watch()}>{state === 'busy' ? 'Adding…' : 'Watch this too'}</button>}
    {state !== 'idle' && state !== 'busy' && <Notice tone="error">{state}</Notice>}</li>;
}
function Options({ product, source, options, more }: { product: Product; /** The version on this page. With two shops it is Amazon's, whatever shop is cheaper. */ source: string; options: Found['options']; more: More | null }) {
  const own = product.shops.find(shop => shop.asin === source) ?? product, prices = new Map(more?.versions.map(version => [version.asin, version.price])), price = (asin: string) => asin === source ? own.available ? own.price : null : prices.get(asin) ?? null;
  const some = [...options].sort((a, b) => Number(b.asin === source) - Number(a.asin === source)), rows = (part: typeof some) => <ul className="options">{part.map(option => <Option key={option.asin} {...option} price={prices.size ? price(option.asin) : null} current={source} />)}</ul>;
  return <section className="versions wrap"><h2>Other versions</h2>{rows(some.slice(0, 6))}{some.length > 6 && <details className="more-of"><summary>{some.length - 6} more</summary>{rows(some.slice(6))}</details>}{more && prices.size > 0 && <p className="small">Prices read {ago(more.at)}. Watch a version to have it checked every day.</p>}</section>;
}
/** Everything the shop's own page says about the product. Parts without an answer are left out. */
export function FullDetails({ product, found, whole = true }: { product: Product; found: Found; whole?: boolean }) {
  const { photos, features, about, stars, bought, rank, seller, sellers, delivery, options, more } = found;
  // Some sellers fill in the shop's own product number as a model name.
  const specs = found.specs.filter(([, value]) => !/^b0[a-z0-9]{8}$/i.test(value));
  if (!found.checked_at) return <section className="full wrap"><h2>Photos and details</h2><p className="full-wait">They will be here after the next check.</p>{extras(product, found).length > 0 && <dl className="facts"><Rows rows={extras(product, found)} /></dl>}</section>;
  // Beside the photos there is room for a short text and the specifications. A long text fills that place alone.
  const beside = photos.length > 0 && specs.length > 0 && features.join('').length + (about?.length ?? 0) / 2 < 380;
  const buyers = product.rating !== null || stars || bought !== null || rank, shop = seller || sellers !== null && sellers > 1 || delivery.length > 0 || (more?.shops.length ?? 0) > 1 || extras(product, found).length > 0;
  // A shop can send pictures alone. All that is known then stands beside smaller photos, so they never face an empty half of the page.
  const text = features.length > 0 || about !== null, alone = photos.length > 0 && !text && !beside;
  return <>
    {(photos.length > 0 || text) && <section className={alone ? 'full full-alone wrap' : 'full wrap'}><Gallery whole={whole} photos={photos} name={shortName(product)} />{alone && <div className="full-words">{!buyers && !shop && <div><h2>Photos</h2><p className="full-name">{product.name ? tidy(product.name) : shortName(product)}</p></div>}{buyers && <Buyers product={product} found={found} />}{shop && <Shop product={product} found={found} />}</div>}{(text || beside) && <div className="full-words">{text && <><h2>About this product</h2><Whole product={product} />{about && <p className="full-about">{about}</p>}{features.length > 0 && <ul>{features.map(text => <li key={text}>{text}</li>)}</ul>}</>}{beside && <Specs specs={specs} />}</div>}</section>}
    {!alone && (buyers || shop) && <section className="pair wrap">{buyers && <Buyers product={product} found={found} />}{shop && <Shop product={product} found={found} />}</section>}
    {more && (more.topics.length > 0 || more.returned) && <Topics more={more} />}
    {specs.length > 0 && !beside && <section className="wrap specs-wide"><Specs specs={specs} /></section>}
    {options.length > 1 && <Options product={product} source={found.source || product.asin} options={options} more={more} />}
  </>;
}
