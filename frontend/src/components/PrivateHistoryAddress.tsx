import { useState } from 'react';
import { Dialog } from './ui';
import { privateHistoryAddress } from '../lib/watchlist';

/** Explicit navigation keeps cross-origin native APIs out of the public client. */
export function PrivateHistoryAddress({ subscription }: { subscription: string }) {
  const [open,setOpen]=useState(false),[message,setMessage]=useState('');
  const address=privateHistoryAddress(subscription,globalThis.location?.origin ?? '');
  if (!address) return null;
  async function copy() { try { await navigator.clipboard.writeText(address!); setMessage('Address copied.'); } catch { setMessage('Copy is unavailable. Select the address above and copy it manually.'); } }
  return <><button className="text-link" onClick={()=>setOpen(true)}>Private saved history</button>
    <Dialog open={open} title="Open private saved history" onClose={()=>setOpen(false)}>
      <p>Open this address in a new tab using the address bar. The trusted local HTTPS workspace checks your account again; native receipts are never loaded through the public app.</p>
      <label className="private-address-label">Private workspace address<input readOnly value={address} onFocus={e=>e.target.select()} /></label>
      <button className="button button-secondary" onClick={()=>void copy()}>Copy private address</button>
      {message&&<p role="status">{message}</p>}
      <p className="muted">Start the existing private HTTPS server if it is unavailable. Do not bypass a certificate error.</p>
    </Dialog></>;
}
