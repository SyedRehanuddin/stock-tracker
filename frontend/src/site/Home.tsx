import { useMemo, useState } from 'react';
import { useAuth } from '../app/auth';
import { answer, inr, shortName } from './answer';
import { demoDate, demoHistory, demoProducts, homeProducts } from './demo-data';
import { Footer, Header } from './Frame';
import { AnswerWords, Field, Photo } from './parts';
import { PriceGraph } from './PriceGraph';
import { sampleHistory } from './source';
import { Stage } from './Stage';
import { Strips } from './Strips';

const memory = demoProducts[2], memoryHistory = demoHistory(memory.id);

function Message({ name, price, target, pin, asin }: { name: string; price: number; target: number; pin: string; asin: string }) {
  return <figure className="message"><div className="message-bubble"><p>At or below your target price</p><p>{name}</p><p>Price: {inr(price)}</p><p>Your target: {inr(target)}</p><p>{pin.length === 6 ? `Confirmed for PIN ${pin}` : 'Confirmed for your PIN'}</p><p className="message-link">amazon.in/dp/{asin}</p></div><figcaption>Example of the Telegram message</figcaption></figure>;
}
export function Home() {
  const { status } = useAuth();
  const [items, setItems] = useState(homeProducts), [chosen, setChosen] = useState(homeProducts[0].id), [touched, setTouched] = useState(false), [pin, setPin] = useState('110001');
  const product = items.find(item => item.id === chosen)!, now = answer(product), history = useMemo(() => demoHistory(chosen), [chosen]);
  const aim = (target: number) => { setTouched(true); setItems(old => old.map(item => item.id === chosen ? { ...item, target } : item)); };
  const start = status === 'authenticated' ? <a className="button" href="#/products">Open my products</a> : <a className="button" href="#/register">Create a free account</a>;
  return <>
    <Field tone={now.tone} className="hero" aria-labelledby="home-title">
      <Header />
      <main id="main" className="hero-main">
        <h1 id="home-title">Should you buy the {product.name} today?</h1>
        <p className="hero-answer" aria-live="polite"><AnswerWords product={product} /></p>
        <div className="hero-photo"><Photo key={product.id} product={product} morph={false} />{now.tone === 'buy' && <p className="ping"><strong>At or below your target price</strong><span>{product.name}</span><span>Price: {inr(product.price!)}</span></p>}</div>
        <div className="hero-stage"><p className="hero-hint">{touched ? now.detail : 'Drag your target up to today’s price.'}</p><Stage key={product.id} product={product} saved={homeProducts.find(item => item.id === chosen)!.target} points={history} onTarget={aim} sample /></div>
        <div className="hero-offer"><p>Stock Tracker watches prices on Amazon.in and messages you on Telegram or by email when one reaches your target.</p><div className="actions"><a className="button" href="#/demo">Try the demo</a>{status === 'authenticated' ? <a className="button button-line" href="#/products">My products</a> : <a className="button button-line" href="#/register">Create account</a>}</div></div>
        <div className="hero-pick" role="group" aria-label="Choose a product">{items.map(item => <button key={item.id} type="button" aria-pressed={item.id === chosen} aria-label={item.name!} onClick={() => { setChosen(item.id); setTouched(false); }}><Photo product={item} morph={false} /></button>)}<span>Sample history.<br />Price read on {demoDate}.</span></div>
      </main>
    </Field>

    <section className="tell"><div><h2>Your price arrives. So does a message.</h2><p>You do not have to keep opening Amazon. A message on Telegram or by email tells you the price, your target and where to buy.</p></div><Message name={product.name!} price={product.target!} target={product.target!} pin={pin} asin={product.asin} /></section>

    <section className="many"><div className="wrap"><h2>Everything you want, closest first.</h2></div><Strips products={items} history={sampleHistory} href={item => '#/demo/' + item.id} morph={false} sample /></section>

    <section className="past wrap"><div className="past-words"><h2>“66% off” does not mean it is cheap.</h2><p>Amazon lists this memory at {inr(memory.list_price!)}, so {inr(memory.price!)} looks like a bargain. The saved prices show what it really sells for.</p></div><PriceGraph points={memoryHistory} target={memory.target} name={memory.name!} sample /><p className="small">{memory.name}. The list price and today’s price are real, read on {demoDate}. The history is a sample.</p></section>

    <section className="clock"><div className="wrap"><h2>Four looks a day, while you do something else.</h2><ol className="clock-line">{['Night', 'Morning', 'Afternoon', 'Evening'].map(part => <li key={part}>{part}</li>)}</ol><p>Each product is checked about every six hours. In a hurry? Press Check now and it looks straight away.</p></div></section>

    <section className="near wrap"><div><h2>The price at your door.</h2><p>Amazon can show different prices in different places. Before a message goes out, the price is looked up again for your PIN code. If that cannot be done, the message says so.</p></div>
      <label className="pin-try"><span>Try a PIN code</span><input inputMode="numeric" autoComplete="off" maxLength={6} value={pin} onChange={event => setPin(event.target.value.replace(/\D/g, '').slice(0, 6))} /><output>{pin.length === 6 && pin[0] !== '0' ? `The message will say: Confirmed for PIN ${pin}` : 'Indian PIN codes have six digits and do not start with 0.'}</output></label></section>

    <section className="limits"><div className="wrap"><h2>Good to know before you start.</h2><dl><div><dt>It never buys for you.</dt><dd>You get a message with a link. The decision stays yours.</dd></div><div><dt>Five products each.</dt><dd>The price checks run on free plans, so everyone gets a fair share.</dd></div><div><dt>Very short deals can slip past.</dt><dd>A price that lasts less than six hours may come and go between two checks.</dd></div><div><dt>Only Amazon.in, for now.</dt><dd>Paste a product link or its ten-character code.</dd></div></dl></div></section>

    <section className="built wrap"><h2>What happens behind the page.</h2><div className="built-flow"><p><strong>Read</strong>A Python job asks Bright Data for each product’s price, stock and photo.</p><p><strong>Decide</strong>The server compares the price with your target, and with the last check, so you are not told twice.</p><p><strong>Confirm</strong>Clair or Amazon Scraper API looks again at your PIN code.</p><p><strong>Tell</strong>The message waits in PostgreSQL until Telegram or the email service has accepted it.</p></div><p>The page is React and TypeScript. The server is FastAPI. Every paid limit is counted before a request is sent, so a crash cannot overspend.</p></section>

    <section className="last field" data-tone="buy"><h2>Name your price.</h2><div className="actions">{start}<a className="button button-line" href={'#/demo/' + product.id}>See the {shortName(product)} in the demo</a></div></section>
    <Footer />
  </>;
}
