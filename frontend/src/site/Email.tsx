import { useEffect, useRef, useState } from 'react';
import { useAuth } from '../app/auth';
import { Notice } from './parts';
import { message, useStore } from './source';

/** Price alerts by email. The first time, a link checks that the address is really theirs. */
export function Email({ now = false }: { /** Starts at once instead of asking first. */ now?: boolean }) {
  const { tracker, account } = useAuth(), { list, setEmail } = useStore();
  const [asked, setAsked] = useState(false), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  async function run(work: () => Promise<void>) {
    setBusy(true); setError('');
    try { await work(); } catch (failure) { setError(message(failure)); } finally { setBusy(false); }
  }
  const start = () => run(async () => { if (await tracker.emailOn()) { setAsked(false); setEmail(true); } else setAsked(true); });
  const begun = useRef(false);
  useEffect(() => { if (now && !begun.current) { begun.current = true; void start(); } });
  const stop = () => run(async () => { await tracker.emailOff(); setAsked(false); setEmail(false); });
  if (!list) return <p role="status">Loading…</p>;
  const address = <strong className="email">{account?.email}</strong>, told = error && <Notice tone="error">{error}</Notice>;
  if (list.email_alerts) return <><p>On. Price alerts also go to {address}.</p><button className="button button-line" disabled={busy} onClick={() => void stop()}>Turn off</button>{told}</>;
  if (!list.email_ready) return <p>Emails can’t be sent right now. Telegram still works.</p>;
  if (asked) return <><p role="status">Almost done. Open the link we sent to {address}. Not there after a few minutes? Look in Spam.</p><button className="button button-line" disabled={busy} onClick={() => void start()}>{busy ? 'Sending…' : 'Send it again'}</button>{told}</>;
  return <><p>Off. Turn it on to get price alerts at {address}. Telegram is faster, and an email can end up in Spam.</p><button className="button" disabled={busy} onClick={() => void start()}>{busy ? 'One moment…' : 'Turn on email alerts'}</button>{told}</>;
}
