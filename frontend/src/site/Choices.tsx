import { useEffect, useRef, useState } from 'react';
import { useAuth } from '../app/auth';
import type { AlertChoices } from '../lib/tracker';
import { Notice } from './parts';
import { message, useStore } from './source';

const kinds: [name: 'lowest' | 'big_drop' | 'new_seller' | 'weekly', title: string, words: string][] = [
  ['lowest', 'Lowest price so far', 'The price is below every price we have seen for it. This starts after 7 days of checks.'],
  ['big_drop', 'Drop of 10% or more', 'Compared with the highest price of the last 7 days.'],
  ['new_seller', 'New seller', 'It is sold by someone we have not seen on that product before.'],
  ['weekly', 'Weekly summary', 'All your products in one message, on Sunday after 10 AM.'],
];
const longest = 16, night = { quiet_from: 22, quiet_until: 7 };
const hourName = (hour: number) => `${hour % 12 || 12} ${hour < 12 ? 'AM' : 'PM'}`;
const lasts = (from: number, until: number) => (until - from + 24) % 24;
const hours = Array.from({ length: 24 }, (_, hour) => hour);

/** Messages a person can add to the two that always come. Each change is saved at once. */
export function Choices() {
  const { tracker } = useAuth(), { list } = useStore();
  const [mine, setMine] = useState<AlertChoices | null>(null), [note, setNote] = useState<{ text: string; bad: boolean } | null>(null), [round, setRound] = useState(0);
  const newest = useRef(0);
  useEffect(() => {
    const controller = new AbortController();
    tracker.choices(controller.signal).then(next => { setMine(next); setNote(null); }).catch((failure: unknown) => { if (!controller.signal.aborted) setNote({ text: message(failure), bad: true }); });
    return () => controller.abort();
  }, [tracker, round]);
  async function save(change: Partial<AlertChoices>) {
    const before = mine, turn = ++newest.current; // Shown at once. Only the newest answer counts when several are on their way.
    setMine(old => old && { ...old, ...change }); setNote(null);
    try { const saved = await tracker.choose(change); if (turn === newest.current) { setMine(saved); setNote({ text: 'Saved.', bad: false }); } }
    catch (failure) { if (turn === newest.current) { setMine(before); setNote({ text: message(failure), bad: true }); } }
  }
  const told = note?.bad ? <Notice tone="error">{note.text}</Notice> : <p className="small" role="status">{note?.text}</p>;
  if (!mine) return note ? <>{told}<button className="button button-line" onClick={() => setRound(n => n + 1)}>Try again</button></> : <p role="status">Loading…</p>;
  const from = mine.quiet_from, until = mine.quiet_until;
  /** Moving one end too far moves the other end along, so every choice in the lists can be saved. */
  const quiet = (start: number, end: number, moved: 'from' | 'until') => {
    const length = lasts(start, end), fits = length === 0 ? 1 : Math.min(length, longest);
    return moved === 'from' ? { quiet_from: start, quiet_until: (start + fits) % 24 } : { quiet_from: (end - fits + 24) % 24, quiet_until: end };
  };
  return <><p>Your target price and restocks always come. Turn on more here. It counts for all your products, in Telegram and by email.</p>
    {list && !list.telegram_linked && !list.email_alerts && <p>Connect Telegram or turn on email first. Until then nothing can reach you.</p>}
    <div className="ticks">
      {kinds.map(([name, title, words]) => <label className="tick" key={name}><input type="checkbox" checked={mine[name]} onChange={event => void save({ [name]: event.target.checked })} /><span><strong>{title}</strong><span>{words}</span></span></label>)}
      <label className="tick"><input type="checkbox" checked={from !== null} onChange={event => void save(event.target.checked ? night : { quiet_from: null, quiet_until: null })} /><span><strong>Quiet hours</strong><span>Messages wait, and come within about an hour after the quiet hours end.</span></span></label>
      {from !== null && until !== null && <div className="quiet"><label>From<select value={from} onChange={event => void save(quiet(Number(event.target.value), until, 'from'))}>{hours.map(hour => <option key={hour} value={hour}>{hourName(hour)}</option>)}</select></label>
        <label>Until<select value={until} onChange={event => void save(quiet(from, Number(event.target.value), 'until'))}>{hours.map(hour => <option key={hour} value={hour}>{hourName(hour)}</option>)}</select></label><p className="small">India time</p></div>}
    </div>
    <p className="small">The first three use Amazon’s general price. They are not checked for your PIN code.</p>{told}</>;
}
