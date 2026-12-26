import type { CSSProperties } from 'react';
import type { Point, Product } from '../lib/tracker';
import { answer, inr, shortName } from './answer';
import { atShop } from './two-shops';
import { distance, sorted, type Order } from './list';
import { AnswerWords, Photo } from './parts';
import { Spark } from './Spark';

/** One row per product, closest to buying first unless another order is chosen. Only the answer is coloured, so the list stays calm. */
export function Strips({ products, href, history, order = 'closest', morph = true, sample = false, whole = false }: { whole?: boolean; products: Product[]; href: (product: Product) => string; history: (id: string, signal: AbortSignal) => Promise<Point[]>; order?: Order; morph?: boolean; sample?: boolean }) {
  return <ul className="strips">{sorted(products, order).map(product => <li key={product.id}><a className="strip" href={href(product)}>
    <span className="strip-answer" data-tone={answer(product).tone} style={{ '--card': 'card-' + product.id } as CSSProperties}><Photo product={product} morph={morph} whole={whole} cut={whole ? product.cutout : null} /><AnswerWords product={product} /></span>
    <span className="strip-name"><strong>{shortName(product)}</strong><span>{distance(product)}{product.stopped ? ' Checks have stopped.' : product.paused && ' Messages are paused.'}</span></span>
    <Spark product={product} load={history} sample={sample} />
    <span className="strip-price">{product.price !== null && <strong>{inr(product.price)}</strong>}{product.price !== null && product.shops.length > 0 && <span className="strip-shop">{atShop(product).trim()}</span>}<span className={product.target === null ? undefined : 'strip-target'}>{product.target === null ? 'No target' : `Target ${inr(product.target)}`}</span></span>
  </a></li>)}</ul>;
}
