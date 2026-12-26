import { useEffect, useMemo, useState } from 'react';
import { answer, day as dayOf, inr, lift, type Tone } from './answer';
import { demoDate, demoHistory, demoLines, demoProducts, homeProducts } from './demo-data';
import { Footer, Header, useMember } from './Frame';
import { AnswerWords, Field, lean, Photo } from './parts';
import { PriceGraph } from './PriceGraph';
import { askDemo, sampleHistory } from './source';
import { Stage } from './Stage';
import type { Product } from '../lib/tracker';
import { Strips } from './Strips';

const steps = [['Paste a link', 'From Amazon.in or Flipkart.'], ['Name your price', 'The most you want to pay for it.'], ['We message you', 'As soon as we see that price.']];
const answers: [tone: Tone, words: string][] = [['buy', 'Buy it: at your target or lower'], ['near', 'Almost: less than 5% away'], ['wait', 'Not yet: still too expensive'], ['none', 'Sold out, or no target set']];
const crossed = demoProducts.find(item => item.id === 'keyboard')!, crossedHistory = demoHistory(crossed.id);

const speaker = demoProducts.find(item => item.id === 'speaker')!;
/** One day of checks. The night's price is the real one, the three before it are samples. */
const day = ([['Morning', 3999], ['Afternoon', 3799], ['Evening', 3599], ['Night', speaker.price!]] as const).map(([part, price]) => ({ part, price, now: answer({ ...speaker, price }) }));

/** The keyboard at both shops, on the last day of its sample history when they differed most. */
const versus = (() => {
  const [amazon, flipkart] = demoLines(crossed.id).map(line => line.points), gap = (index: number) => Math.abs(amazon[index].price! - flipkart[index].price!);
  const at = amazon.reduce((best, _, index) => gap(index) >= gap(best) ? index : best, 0), prices = [{ shop: 'Amazon', price: amazon[at].price! }, { shop: 'Flipkart', price: flipkart[at].price! }];
  return { prices, best: Math.min(...prices.map(entry => entry.price)), gap: gap(at), day: dayOf(amazon[at].checked_at) };
})();

/** The same lines and buttons as the real one (backend/app/tracker/cards.py). */
function Message({ product, price, target, pin }: { product: Product; price: number; target: number; pin: string }) {
  return <figure className="message"><div className="message-bubble"><Photo key={product.id} product={product} morph={false} /><p>🟢 Buy it: {inr(price)}</p><p>{product.name}</p><p>{price < target ? `${inr(target - price)} below` : 'Exactly at'} your target of {inr(target)}</p><p>{/^[1-9]\d{5}$/.test(pin) ? `Confirmed for PIN ${pin}` : 'Confirmed for your PIN'}</p></div>
    <div className="message-buttons" aria-hidden><span>Open on Amazon</span><span>I bought it</span><span>Price chart</span><span>Change target</span><span>Pause messages</span></div><figcaption>An example of the message in Telegram</figcaption></figure>;
}
export function Home() {
  const member = useMember();
  useEffect(() => { void askDemo(); }, []);
  const [items, setItems] = useState(homeProducts), [chosen, setChosen] = useState(homeProducts[0].id), [touched, setTouched] = useState(false), [pin, setPin] = useState('110001');
  const product = items.find(item => item.id === chosen)!, now = answer(product), history = useMemo(() => demoHistory(chosen), [chosen]);
  const aim = (target: number) => { setTouched(true); setItems(old => old.map(item => item.id === chosen ? { ...item, target } : item)); };
  return <>
    <Field tone={now.tone} className={touched ? 'hero moved' : 'hero'} aria-labelledby="home-title">
      <Header />
      <main id="main" className="hero-main">
        <h1 id="home-title">Should you buy the {product.name} today?</h1>
        <p className="hero-answer" aria-live="polite"><AnswerWords product={product} /></p>
        <div className="hero-photo" data-answer={now.tone} style={{ transform: lift(product) }} {...lean}><Photo key={product.id} product={product} morph={false} />{now.tone === 'buy' && <p className="ping"><strong>Your price is here</strong><span>{product.name}</span><span>Price: {inr(product.price!)}</span></p>}</div>
        <p className="hero-hint">{now.tone === 'buy' ? now.detail : <><span>It costs {inr(product.price!)}.</span> <span>Your target is {inr(product.target!)}.</span></>}</p>
        <p className="hero-near">{touched && now.detail}</p>
        <div className="hero-stage"><Stage key={product.id} product={product} saved={homeProducts.find(item => item.id === chosen)!.target} points={history} onTarget={aim} sample hint={touched ? undefined : 'Drag it up'} /></div>
        <div className="hero-offer"><p>BuyYet watches Amazon.in and Flipkart, and messages you when it costs what you want to pay. It’s free.</p><div className="actions">{member ? <a className="button" href="#/products">Open my products</a> : <><a className="button" href="#/demo">Try the demo</a><a className="button button-line" href="#/register">Create account</a></>}</div></div>
        <div className="hero-pick" role="group" aria-label="Choose a product">{items.map(item => <button key={item.id} type="button" aria-pressed={item.id === chosen} aria-label={item.name!} onClick={() => { setChosen(item.id); setTouched(false); }}><Photo product={item} morph={false} /></button>)}<span>A demo with the real price of {demoDate}. The history and the target are samples.</span></div>
      </main>
    </Field>

    <section className="steps wrap" aria-label="How it works"><ol>{steps.map(([title, words]) => <li key={title}><h2>{title}</h2><p>{words}</p></li>)}</ol></section>

    <section className="tell field" data-tone="buy"><div className="tell-words"><h2>Get a message when it hits your price</h2><p>It comes on Telegram or by email, with a button that opens the product in the shop.</p>
      <label className="pin-try"><span>Prices can differ between cities. Add your PIN code, and yours is checked before we message you.</span><input inputMode="numeric" autoComplete="off" aria-label="Try a PIN code" maxLength={6} value={pin} onChange={event => setPin(event.target.value.replace(/\D/g, '').slice(0, 6))} /><output>{pin.length === 6 && pin[0] !== '0' ? '' : 'Indian PIN codes have six digits and don’t start with 0.'}</output></label></div><Message product={product} price={product.target!} target={product.target!} pin={pin} /></section>

    {!member && <section className="many"><div className="wrap"><h2>The closest to your price comes first</h2>
      <ul className="answers">{answers.map(([tone, words]) => <li key={tone} data-tone={tone}>{words}</li>)}</ul></div><Strips products={demoProducts} history={sampleHistory} href={item => '#/demo/' + item.id} morph={false} sample /></section>}

    <section className="versus"><div className="wrap"><div className="past-words"><h2>Compare Amazon and Flipkart</h2><p>Add the link from both shops. You see both prices side by side, and one target counts for both.</p></div>
      <div className="versus-row"><Photo product={crossed} morph={false} /><ul>{versus.prices.map(({ shop, price }) => <li key={shop} data-best={price === versus.best || undefined}><h3>{shop}</h3><strong>{inr(price)}</strong><span>{price === versus.best ? `${inr(versus.gap)} cheaper` : `${inr(versus.gap)} more`}</span></li>)}</ul></div>
      <p className="small">{crossed.name} on {versus.day}. These two prices are a sample.</p></div></section>

    <section className="past wrap"><div className="past-words"><h2>“47% off” doesn’t mean it is cheap</h2><p>Amazon asks {inr(crossed.price!)} for this keyboard and calls it 47% off. Its old price of {inr(crossed.list_price!)} is far above this whole graph.</p></div><PriceGraph points={crossedHistory} target={crossed.target} name={crossed.name!} sample /><p className="small">{crossed.name}. Amazon’s old price and today’s price are real, read on {demoDate}. The history is a sample.</p></section>

    <section className="clock"><div className="wrap"><div className="clock-words"><h2>Checked two to four times a day</h2><p>That includes the night. If you don’t want to wait, press Check now on a product, and you see today’s price in about a minute.</p></div>
      <ol className="day">{day.map(({ part, price, now }) => <li key={part} data-tone={now.tone}><span>{part}</span>{part === 'Night' && <Photo product={speaker} morph={false} />}<strong>{now.words}</strong><b>{inr(price)}</b></li>)}</ol>
      <p className="small">An example day for the {speaker.name}, with a target of {inr(speaker.target!)}.</p></div></section>

    <section className="limits"><div className="wrap"><h2>Before you start</h2><dl><div><dt>It never buys anything</dt><dd>You get a message with a link, and you decide.</dd></div><div><dt>You can watch five products</dt><dd>The site is free, so every account has the same limit.</dd></div><div><dt>Very short deals can be missed</dt><dd>A price that lasts only an hour or two can come and go between two checks.</dd></div></dl></div></section>

    <section className="last field" data-tone="buy"><h2>Name<br />your price.</h2><Photo key={product.id} product={product} morph={false} /><div className="actions">{member ? <a className="button" href="#/products">Open my products</a> : <><a className="button" href="#/register">Create a free account</a><a className="button button-line" href={'#/demo/' + product.id}>See it in the demo</a></>}</div></section>
    <Footer />
  </>;
}
