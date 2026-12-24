import {useState,type FormEvent} from 'react';
import {Dialog} from './ui';
import {fullTime,productName} from '../lib/model';
import {configuredInterval,deliveryLabel,type ManagedEntry} from '../lib/watchlist';
import {trackingChanges} from '../lib/watchlist-contracts';
import type {TrackingPatch} from '../lib/contracts';
import type {AuthError} from '../lib/browser-auth';

export function WatchlistTrackingEditor({entry,suspended,busy,locked,error,retryDisabled,onClose,onReload,onSubmit}:{
  entry:ManagedEntry;suspended:boolean;busy:boolean;locked:boolean;error:AuthError|null;retryDisabled:boolean;
  onClose:()=>void;onReload:()=>void;onSubmit:(input:TrackingPatch)=>void;
}){
  const [paused,setPaused]=useState(entry.tracking.paused),[interval,setInterval]=useState(String(entry.tracking.interval_seconds));
  const [validation,setValidation]=useState(''),[notice,setNotice]=useState('');
  const disabled=busy||locked;
  function clearFeedback(){setValidation('');setNotice('');}
  function save(event:FormEvent){
    event.preventDefault();if(disabled||suspended||!entry.product.simulated)return;
    let changes:TrackingPatch;
    try{changes=trackingChanges(entry.tracking,paused,interval);}catch{setNotice('');setValidation('Use a whole number of seconds from 60 to 2,147,483,647.');return;}
    setValidation('');
    if(!Object.keys(changes).length){setNotice('No tracking changes to save.');return;}
    setNotice('');onSubmit(changes);
  }
  return <Dialog open={!suspended} title="Tracking settings" onClose={()=>{if(!suspended)onClose();}} dismissible={!busy} className="watchlist-editor watchlist-tracking">
    <p className="tracking-editor-product"><strong>{productName(entry.product.display_name)}</strong><span>{deliveryLabel(entry)}</span></p>
    {entry.product.simulated?<form onSubmit={save} aria-busy={busy}>
      <p className="muted">Configure this fictional subscription. These settings do not authorize live Amazon checks, spending or notifications.</p>
      <label className="tracking-pause"><input type="checkbox" aria-label="Pause fictional subscription" aria-describedby="tracking-pause-help" checked={paused} disabled={disabled} onChange={e=>{setPaused(e.target.checked);clearFeedback();}}/><span>Pause fictional subscription<small id="tracking-pause-help">Resume permits existing mock scheduling only; it does not start a worker.</small></span></label>
      <label htmlFor="watchlist-interval">Check interval (seconds)<input id="watchlist-interval" inputMode="numeric" value={interval} maxLength={10} disabled={disabled} onChange={e=>{setInterval(e.target.value);clearFeedback();}} aria-describedby="watchlist-interval-help" /></label>
      <p id="watchlist-interval-help" className="muted">Saved interval: {configuredInterval(entry.tracking.interval_seconds)}. Interval changes apply after the next completed mock check; the saved due time is preserved.</p>
      <p className="muted">Saved schedule time: <time dateTime={entry.tracking.next_check_at}>{fullTime(entry.tracking.next_check_at)}</time>. This does not confirm that a worker is running.</p>
      {validation&&<p role="alert">{validation}</p>}{notice&&<p role="status">{notice}</p>}
      {error&&<div className="inline-error" role="alert"><p>{error.message}</p>{locked&&<button type="button" className="button button-secondary" disabled={retryDisabled} onClick={onReload}>Reload watchlist before retrying</button>}</div>}
      <div className="watchlist-dialog-actions"><button type="button" className="button button-secondary" disabled={busy} onClick={onClose}>Cancel</button><button type="submit" className="button button-primary" disabled={disabled}>{busy?'Saving…':'Save tracking settings'}</button></div>
    </form>:<>
      <p className="tracking-dormant">Real monitoring remains paused. Adding a product or editing its label grants no provider execution permission.</p>
      <dl className="tracking-saved"><div><dt>Subscription state</dt><dd>{entry.tracking.status}</dd></div><div><dt>Saved desired interval</dt><dd>{configuredInterval(entry.tracking.interval_seconds)}</dd></div><div><dt>Automatic checks</dt><dd>Disabled</dd></div></dl>
      <p className="muted">Clair interval preferences are managed in the private workspace under Monitoring &amp; notifications. Provider authorization, funding and owner consent stay separate. ASA monitoring remains blocked.</p>
      <div className="watchlist-dialog-actions"><button className="button button-secondary" onClick={onClose}>Done</button></div>
    </>}
  </Dialog>;
}
