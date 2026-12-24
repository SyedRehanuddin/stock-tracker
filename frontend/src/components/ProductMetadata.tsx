import { ImageOff } from 'lucide-react';
import { useEffect, useState } from 'react';
import { receiptAge, type MetadataView } from '../lib/product-presentation';
import { formatINR } from '../lib/tracking';
import { fullTime } from '../lib/model';
import '../styles/product-metadata.css';

export function ProductMetadataFields({ view }: { view: MetadataView }) {
  const missing = view.state === 'WITHHELD' ? 'Not available for display' : 'Not recorded';
  return <div className="product-metadata">
    <dl className="product-metadata-values">
      <div><dt>{view.referenceKind === 'MRP' ? 'MRP reference' : view.referenceKind === 'LIST_PRICE' ? 'List price reference' : 'Reference price'}</dt><dd>{view.reference ? <>{formatINR(view.reference)}<span className="product-discount">{view.discount}% below reference</span></> : missing}</dd></div>
      <div><dt>Customer rating</dt><dd>{view.rating !== null ? `${view.rating} / 5` : missing}{view.ratingsCount !== null && <span className="product-rating-count">{view.ratingsCount.toLocaleString('en-IN')} ratings</span>}</dd></div>
      <div><dt>Written reviews</dt><dd>Not supplied separately</dd></div>
    </dl>
    <p className="product-metadata-note">{view.state === 'FICTIONAL' ? 'Synthetic metadata · offline preview only. Reference price is not a tracked high.' : 'Source title, photo, reference price and ratings remain unavailable for display until permission is verified.'}</p>
  </div>;
}

/** Original interface glyph; no remote URL, preload, image proxy or product-photo inference. */
export function ProductImageFallback({ compact = false }: { compact?: boolean }) {
  return <div className={'product-image-fallback' + (compact ? ' product-image-fallback-compact' : '')}>
    <ImageOff size={compact ? 27 : 42} strokeWidth={1.2} aria-hidden />
    <span>Photo unavailable</span>{!compact && <small>Display permission unverified</small>}
  </div>;
}

export function SavedReceiptTime({ received }: { received: string | null }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => { const timer = window.setInterval(() => setNow(Date.now()), 60000); return () => clearInterval(timer); }, []);
  return <p className="product-receipt-time">{received && <time dateTime={received}>{fullTime(received)}</time>}<span>{receiptAge(received, now)} · source freshness unverified</span></p>;
}
