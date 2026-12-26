import { useCallback, useEffect, useState, type CSSProperties } from 'react';
import { AuthError } from '../lib/browser-auth';
import { shared, shopOf, type GoodPrice, type Product, type Shared } from '../lib/tracker';
import { Compare } from './Compare';
import { verdict as compared } from './two-shops';
import { ago, inr, shortName, type Tone } from './answer';
import { homeProducts } from './demo-data';
import { FullDetails, GoodPriceSection } from './Details';
import { Account, Footer, Mark, Scene, useMember, Waiting } from './Frame';
import { Field, Ground, lean, Photo } from './parts';
import { PriceGraph } from './PriceGraph';
import { Trace } from './Stage';
import './shared.css';

/** The server says the same in the preview picture (backend/app/tracker/sharing.py). Green is a good price, yellow is no reason to hurry. */
export function verdict({ checked_at, available, price }: Product, { kind, days }: GoodPrice): { tone: Tone; words: string } {
  if (checked_at === null) return { tone: 'none', words: 'The first price is on its way.' };
  if (!available || price === null || kind === 'none') return { tone: 'none', words: 'There is no price right now.' };
  if (kind === 'early') return { tone: 'none', words: 'Too early to say if that is a good price.' };
  if (kind === 'lowest') return { tone: 'buy', words: `The lowest price in ${days} days.` };
  if (kind === 'low') return { tone: 'buy', words: 'Less than it usually costs.' };
  return { tone: 'wait', words: kind === 'high' ? 'More than it usually costs.' : 'About what it usually costs.' };
}
export const bigWords = ({ checked_at, available, price }: Product) => checked_at === null ? 'No price yet.' : available && price !== null ? inr(price) : 'Sold out.';

const offline = () => new AuthError('unavailable', 'The site didn’t answer. It can take a minute to wake up. Try again.');
export async function readShared(code: string, signal?: AbortSignal, transport: typeof fetch = (...request) => fetch(...request)): Promise<Shared> {
  const ended = new AuthError('not-found', 'This link doesn’t work any more.');
  if (!/^[A-Za-z0-9]{22}$/.test(code)) throw ended;
  const timeout = AbortSignal.timeout(60_000);
  let response: Response;
  try { response = await transport('/api/tracker/shared/' + code, { headers: { Accept: 'application/json' }, credentials: 'omit', cache: 'no-store', redirect: 'error', referrerPolicy: 'same-origin', signal: signal ? AbortSignal.any([signal, timeout]) : timeout }); }
  catch { throw offline(); }
  if (response.status === 404) throw ended;
  if (!response.ok) throw offline();
  return shared(await response.json().catch(() => null));
}
/** Links lead back to the start of the site, not to a # on this address. */
function Top() {
  const member = useMember();
  return <header className="top top-shared"><Mark href="/#/" /><nav aria-label="Main">{member ? <><a className="button" href="/#/products">My products</a><Account /></> : <><a className="top-wide" href="/#/demo">Demo</a><a className="button" href="/#/register">Create account</a></>}</nav></header>;
}
function Open({ found: { product, points, details, lines } }: { found: Shared }) {
  const { tone, words } = verdict(product, details.good_price), big = bigWords(product), name = shortName(product), member = useMember(), traced = points.some(point => point.price !== null);
  return <><Field tone={tone} as="div" className={'one shared' + (traced ? '' : ' one-bare')}>
      <Top />
      <main id="main" className="one-main">
        <div className="one-title"><h1 tabIndex={-1}>{name}</h1></div>
        <p className="one-answer"><span className="answer" style={{ '--letters': big.length } as CSSProperties}>{big}</span></p>
        <div className="one-photo" data-answer={tone} style={{ transform: tone === 'buy' ? 'scale(1.08)' : undefined }} {...lean}><Photo product={product} morph={false} whole cut={product.cutout} /></div>
        <p className="one-detail">{words}{product.shops.length > 0 && ' ' + compared(product.shops).short}</p>
        <div className="one-stage"><Trace points={points} /></div>
        <div className="one-tools"><p>{product.checked_at === null ? 'Not checked yet.' : `Read from ${shopOf(product.asin) === 'Amazon' ? 'Amazon.in' : 'Flipkart'} ${ago(product.checked_at)}.`}</p><a className="button" href={product.url} target="_blank" rel="noreferrer">Open on {shopOf(product.asin)}</a></div>
      </main>
      {!traced && <Ground line={product.checked_at === null ? 'draw' : 'cut'} />}
    </Field>
    {product.shops.length > 0 && <Compare product={product} lines={lines} fixed />}
    {points.length > 1 && <section className="past wrap"><h2>Price history</h2><PriceGraph points={points} lines={lines} target={null} name={name} /></section>}
    {product.checked_at !== null && <div className="shared-worth"><GoodPriceSection product={product} found={details} /></div>}
    {details.checked_at && <FullDetails product={product} found={details} />}
    <section className="last field" data-tone="buy"><h2>Name<br />your price.</h2><Photo product={homeProducts[0]} morph={false} /><p>BuyYet checks the price two to four times a day, and messages you when it reaches the amount you want to pay.</p><div className="actions">{member ? <a className="button" href="/#/products">Open my products</a> : <><a className="button" href="/#/register">Create a free account</a><a className="button button-line" href="/#/demo">Try the demo</a></>}</div></section>
    <Footer />
  </>;
}
export function SharedPage({ code }: { code: string }) {
  const member = useMember(), [found, setFound] = useState<Shared | null>(null), [problem, setProblem] = useState<AuthError | null>(null), [round, setRound] = useState(0);
  const again = useCallback(() => { setProblem(null); setRound(n => n + 1); }, []);
  useEffect(() => {
    const controller = new AbortController();
    readShared(code, controller.signal).then(setFound).catch((failure: unknown) => { if (!controller.signal.aborted) setProblem(failure instanceof AuthError ? failure : offline()); });
    return () => controller.abort();
  }, [code, round]);
  useEffect(() => { document.title = (found ? `${shortName(found.product)}: ${bigWords(found.product).replace(/\.$/, '')}` : problem?.kind === 'not-found' ? 'Link not working' : 'Price') + ' | BuyYet'; }, [found, problem]);
  if (found) return <Open found={found} />;
  if (!problem) return <Waiting words="Loading the price." head={<Top />} />;
  if (problem.kind === 'not-found') return <Scene title="This link no longer works." words="Its owner stopped sharing it, or a part of the address is missing." tone="none" line="cut" head={<Top />}><div className="actions"><a className="button" href="/#/">See what BuyYet does</a>{!member && <a className="button button-line" href="/#/demo">Try the demo</a>}</div></Scene>;
  return <Scene title="No answer." words={<span role="alert">{problem.message}</span>} tone="none" line="cut" head={<Top />}><div className="actions"><button className="button" onClick={again}>Try again</button></div></Scene>;
}
