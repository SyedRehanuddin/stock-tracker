import { useState } from 'react';
import { Email } from './Email';
import { useStore } from './source';
import { Telegram } from './Telegram';

/** Asked as long as no message can arrive. The way that is chosen opens right here, and stays to say that it worked. */
export function Reach({ stopped = false }: { /** Checks have stopped, because nobody can be told about them. */ stopped?: boolean }) {
  const { list } = useStore(), [way, setWay] = useState<'telegram' | 'email' | null>(null), reached = list?.telegram_linked || list?.email_alerts;
  if (!list || !way && reached) return null;
  return <section className="nudge" aria-labelledby="reach"><div className="nudge-words"><h2 id="reach">{reached ? 'We can message you now.' : 'Where should we message you?'}</h2>
      {reached ? <p role="status">You get a message when a product reaches your target or is back in stock. You can change this in <a href="#/settings">Settings</a>.</p> : !way && <p>{stopped ? 'No message can reach you, and then prices are only checked for 7 days. Choose one, and the checks start again.' : 'Without one of these, no message can reach you, and a price is only checked for 7 days.'}</p>}</div>
    {!reached && (list.email_ready || way !== 'telegram') && <div className="actions" role={way ? 'group' : undefined} aria-label={way ? 'Another way' : undefined}>{way !== 'telegram' && <button className={'button' + (way ? ' button-line' : '')} onClick={() => setWay('telegram')}>Telegram</button>}{way !== 'email' && list.email_ready && <button className={'button' + (way ? ' button-line' : '')} onClick={() => setWay('email')}>Email</button>}</div>}
    {way && !reached && <div className="nudge-way">{way === 'telegram' ? <Telegram now /> : <Email now />}</div>}</section>;
}
