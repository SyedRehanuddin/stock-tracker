import { useCallback, useEffect, useRef, useState } from 'react';
import { encode } from 'uqr';
import { useAuth } from '../app/auth';
import { Notice } from './parts';
import { message, useStore } from './source';

interface Invite { url: string; web: string; bot: string; text: string; until: number }
const LOOK_EVERY = 5000;
/** Telegram Web opens the bot from this address with the code already in it. The part after # is never sent to a server. */
const inBrowser = (bot: string, code: string) => 'https://web.telegram.org/k/#?tgaddr=' + encodeURIComponent(`tg://resolve?domain=${bot}&start=${code}`);

/** Made in the browser, so the private code never goes to another service. Always dark on white, or phones cannot read it. */
function QrCode({ text }: { text: string }) {
  const { data, size } = encode(text, { border: 3 });
  const path = data.map((row, y) => row.map((dark, x) => dark ? `M${x} ${y}h1v1h-1z` : '').join('')).join('');
  return <svg className="qr" viewBox={`0 0 ${size} ${size}`} role="img" aria-label="QR code that opens the bot in Telegram" shapeRendering="crispEdges"><path d={`M0 0h${size}v${size}h-${size}z`} fill="#fff" /><path d={path} fill="#17130a" /></svg>;
}
function CopyLine({ text }: { text: string }) {
  const field = useRef<HTMLInputElement>(null), [note, setNote] = useState('');
  async function copy() {
    try { await navigator.clipboard.writeText(text); setNote('Copied.'); }
    catch { field.current?.select(); setNote('Press Ctrl and C to copy it.'); }
  }
  return <><div className="copy-line"><input ref={field} readOnly value={text} aria-label="Message for the bot" onFocus={event => event.target.select()} /><button type="button" className="button button-line" onClick={() => void copy()}>Copy</button></div><p className="small" role="status">{note}</p></>;
}
export function Telegram() {
  const { tracker } = useAuth(), { list, setTelegram } = useStore();
  const [invite, setInvite] = useState<Invite | null>(null), [over, setOver] = useState(false), [note, setNote] = useState<{ text: string; bad: boolean } | null>(null), [busy, setBusy] = useState(false);
  const asking = useRef(false);
  async function run(work: () => Promise<void>) {
    setBusy(true); setNote(null);
    try { await work(); } catch (failure) { setNote({ text: message(failure), bad: true }); } finally { setBusy(false); }
  }
  const start = () => run(async () => {
    const { url, minutes } = await tracker.telegramLink(), address = new URL(url), bot = address.pathname.slice(1), code = address.searchParams.get('start') ?? '';
    setOver(false);
    setInvite({ url, web: inBrowser(bot, code), bot, text: '/start ' + code, until: Date.now() + minutes * 60_000 });
  });
  const look = useCallback(async () => {
    if (asking.current) return false;
    asking.current = true;
    try {
      if (!await tracker.telegramConfirm()) return false;
      setTelegram(true); setInvite(null); setNote({ text: 'Connected. Messages will arrive in Telegram.', bad: false });
      return true;
    } finally { asking.current = false; }
  }, [tracker, setTelegram]);
  // Start is often pressed on a phone while this page stays open, so the page keeps looking by itself.
  useEffect(() => {
    if (!invite || over) return;
    const again = () => {
      if (Date.now() >= invite.until) setOver(true);
      else if (document.visibilityState === 'visible') look().catch(() => { /* It is tried again in a moment. */ });
    };
    const timer = window.setInterval(again, LOOK_EVERY), end = window.setTimeout(() => setOver(true), Math.max(0, invite.until - Date.now()));
    document.addEventListener('visibilitychange', again);
    return () => { window.clearInterval(timer); window.clearTimeout(end); document.removeEventListener('visibilitychange', again); };
  }, [invite, over, look]);
  if (!list) return <p role="status">Loading…</p>;
  const told = note && <Notice tone={note.bad ? 'error' : 'plain'}>{note.text}</Notice>;
  if (list.telegram_linked) return <><p>Connected. You get a message when a product reaches your target or is back in stock. You can choose more below, and pause a product on its page.</p><button className="button button-line" disabled={busy} onClick={() => void run(async () => { await tracker.telegramUnlink(); setTelegram(false); setNote({ text: 'Disconnected. No more messages will be sent there.', bad: false }); })}>Disconnect</button>{told}</>;
  if (!invite || over) return <><p>{over ? 'That code has run out. Make a new one to go on.' : list.email_alerts ? 'Not connected. Alerts only come by email.' : 'Not connected, so no messages can reach you.'}</p><button className="button" disabled={busy} onClick={() => void start()}>{busy ? 'Preparing…' : over ? 'Make a new code' : 'Connect Telegram'}</button>{told}</>;
  return <div className="link-ways">
    <section className="link-phone"><QrCode text={invite.url} /><div><h3>Use your phone</h3><ol><li>Point your phone’s camera at this code.</li><li>Open the link it shows. Telegram opens.</li><li>Press Start.</li></ol></div></section>
    <section className="link-here"><h3>Use this device</h3><p>The bot opens with your code already in it. Press Start if you see that button. If you have used the bot before, the code is sent by itself.</p>
      <div className="link-buttons"><a className="button" href={invite.web} target="_blank" rel="noreferrer">Open in Telegram Web</a><a className="button button-line" href={invite.url} target="_blank" rel="noreferrer">Open in the Telegram app</a></div>
      <p className="small">Telegram Web asks you to sign in the first time. The app button only works if the app is installed here.</p></section>
    <details className="link-other"><summary>Nothing happened? Send the code yourself</summary><p>Send this message to <strong>@{invite.bot}</strong> in Telegram:</p><CopyLine text={invite.text} /></details>
    <section className="link-wait"><p role="status">Waiting for Telegram. This page changes by itself. The code is only for you and works until {new Intl.DateTimeFormat('en-IN', { hour: 'numeric', minute: '2-digit' }).format(invite.until)}.</p>
      <button className="button button-line" disabled={busy} onClick={() => void run(async () => { if (!await look()) setNote({ text: 'Nothing has arrived yet. Press Start in Telegram or send the message, then try again.', bad: true }); })}>{busy ? 'Looking…' : 'Look now'}</button>{told}</section>
  </div>;
}
