import { useMemo, useState } from 'react';
import { answer, inr, lift, shortName, type Tone } from './answer';
import { demoDate, demoHistory, demoProducts, homeProducts } from './demo-data';
import { Footer, Header, useMember } from './Frame';
import { AnswerWords, Field, lean, Photo } from './parts';
import { PriceGraph } from './PriceGraph';
import { sampleHistory } from './source';
import { Stage } from './Stage';
import { Strips } from './Strips';

const answers: [tone: Tone, words: string][] = [['buy', 'Buy it: at your target or lower'], ['near', 'Almost: less than 5% away'], ['wait', 'Not yet: still too expensive'], ['none', 'Sold out, or no target set']];
const crossed = demoProducts.find(item => item.id === 'keyboard')!, crossedHistory = demoHistory(crossed.id);

/** The same lines and buttons as the real one (backend/app/tracker/cards.py). */
function Message({ name, price, target, pin }: { name: string; price: number; target: number; pin: string }) {
  return <figure className="message"><div className="message-bubble"><p>🟢 Buy it: {inr(price)}</p><p>{name}</p><p>Your target: {inr(target)}</p><p>{/^[1-9]\d{5}$/.test(pin) ? `Confirmed for PIN ${pin}` : 'Confirmed for your PIN'}</p></div>
    <div className="message-buttons" aria-hidden><span>Open on Amazon</span><span>I bought it</span><span>Price chart</span></div><figcaption>An example of the message in Telegram</figcaption></figure>;
}
export function Home() {
  const member = useMember();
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
        <div className="hero-stage"><p className="hero-hint">{touched ? now.detail : 'Drag your target up to today’s price.'}</p><Stage key={product.id} product={product} saved={homeProducts.find(item => item.id === chosen)!.target} points={history} onTarget={aim} sample /></div>
        <div className="hero-offer"><p>Stock Tracker watches the price for you, and messages you on Telegram or by email when it reaches your target.</p><div className="actions">{member ? <a className="button" href="#/products">Open my products</a> : <><a className="button" href="#/demo">Try the demo</a><a className="button button-line" href="#/register">Create account</a></>}</div></div>
        <div className="hero-pick" role="group" aria-label="Choose a product">{items.map(item => <button key={item.id} type="button" aria-pressed={item.id === chosen} aria-label={item.name!} onClick={() => { setChosen(item.id); setTouched(false); }}><Photo product={item} morph={false} /></button>)}<span>Price read on {demoDate}. The history is a sample.</span></div>
      </main>
    </Field>

    <section className="tell"><div><h2>The price gets there. You get a message.</h2><p>No need to keep opening the shop to look. The message comes on Telegram or by email, with the price and a button that takes you to the product.</p></div><Message name={product.name!} price={product.target!} target={product.target!} pin={pin} /></section>

    {!member && <section className="many"><div className="wrap"><h2>Everything you want, closest first.</h2>
      <ul className="answers">{answers.map(([tone, words]) => <li key={tone} data-tone={tone}>{words}</li>)}</ul></div><Strips products={demoProducts} history={sampleHistory} href={item => '#/demo/' + item.id} morph={false} sample /></section>}

    <section className="past wrap"><div className="past-words"><h2>“47% off” doesn’t mean it is cheap.</h2><p>Amazon crosses out {inr(crossed.list_price!)} for this keyboard and asks {inr(crossed.price!)}. Only saved prices can tell you whether that is a deal or just the usual price.</p></div><PriceGraph points={crossedHistory} target={crossed.target} name={crossed.name!} sample /><p className="small">{crossed.name}. The crossed-out price and today’s price are real, read on {demoDate}. The history is a sample.</p></section>

    <section className="clock"><div className="wrap"><h2>It keeps looking, even while you sleep.</h2><ol className="clock-line">{['Night', 'Morning', 'Afternoon', 'Evening'].map(part => <li key={part}>{part}</li>)}</ol><p>Every price is checked two to four times a day, at night too. Can’t wait? Press Check now on a product and you see today’s price in about a minute.</p></div></section>

    <section className="near wrap"><div><h2>The price at your door.</h2><p>The same product can cost more in one city than in another. Add your PIN code, and the price is checked again for your area before we message you. If that check fails, the message says so.</p></div>
      <label className="pin-try"><span>Try a PIN code</span><input inputMode="numeric" autoComplete="off" maxLength={6} value={pin} onChange={event => setPin(event.target.value.replace(/\D/g, '').slice(0, 6))} /><output>{pin.length === 6 && pin[0] !== '0' ? `The message will say: Confirmed for PIN ${pin}` : 'Indian PIN codes have six digits and don’t start with 0.'}</output></label></section>

    <section className="limits"><div className="wrap"><h2>Good to know before you start.</h2><dl><div><dt>It never buys for you.</dt><dd>You get a message with a link. The decision stays yours.</dd></div><div><dt>Your list has a limit.</dt><dd>The site is free to use, so every account can watch five products at a time.</dd></div><div><dt>Very short deals can slip past.</dt><dd>A price that lasts only an hour or two can come and go between checks.</dd></div><div><dt>It works with Amazon.in and Flipkart.</dt><dd>Copy the link of a product there and paste it here. When both sell it, add both links and see which one is cheaper. PIN codes work for Amazon only.</dd></div></dl></div></section>

    <section className="last field" data-tone="buy"><h2>Name your price.</h2><div className="actions">{member ? <a className="button" href="#/products">Open my products</a> : <><a className="button" href="#/register">Create a free account</a><a className="button button-line" href={'#/demo/' + product.id}>See the {shortName(product)} in the demo</a></>}</div></section>
    <Footer />
  </>;
}
