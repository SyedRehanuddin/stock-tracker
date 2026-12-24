import type { Point, Product } from '../lib/tracker';
import { answer, byCloseness, inr, shortName } from './answer';
import { AnswerWords, Photo } from './parts';
import { Spark } from './Stage';

/** One row per product, closest to buying first. Only the answer is coloured, so the list stays calm. */
export function Strips({ products, href, history, morph = true }: { products: Product[]; href: (product: Product) => string; history: (id: string, signal: AbortSignal) => Promise<Point[]>; morph?: boolean }) {
  return <ul className="strips">{[...products].sort(byCloseness).map(product => {
    const { tone, detail } = answer(product);
    return <li key={product.id}><a className="strip" href={href(product)}>
      <span className="strip-answer" data-tone={tone}><Photo product={product} morph={morph} /><AnswerWords product={product} /></span>
      <span className="strip-name"><strong>{shortName(product)}</strong><span>{product.paused ? 'Messages are paused.' : detail}</span></span>
      <Spark id={product.id} target={product.target} load={history} />
      <span className="strip-price">{product.price !== null && <strong>{inr(product.price)}</strong>}<span>{product.target === null ? 'No target' : `Target ${inr(product.target)}`}</span></span>
    </a></li>;
  })}</ul>;
}
