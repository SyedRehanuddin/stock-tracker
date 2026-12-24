/** Shared browser/proxy allowlist. No activation, owner overrides or mutation paths. */
export type EvidenceOrigin = 'UNVERIFIED' | 'OFFLINE_FIXTURE';
const id = '[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}';
const uuid = new RegExp('^' + id + '$');
export const trackingProxyPattern = '^/api/watchlist/' + id + '/streams(?:/' + id + '/(?:summary|price-history))?\\?';
const fail = (): never => { throw new Error('Unsupported local tracking read.'); };
export function trackingPath(subscription: string, kind: 'streams' | 'summary' | 'price-history', origin: EvidenceOrigin, stream?: string, options: { limit?: number; cursor?: string | null; after?: number; through?: number } = {}): string {
  if (!uuid.test(subscription) || !['UNVERIFIED', 'OFFLINE_FIXTURE'].includes(origin) || !['streams', 'summary', 'price-history'].includes(kind) || (kind !== 'streams' && (!stream || !uuid.test(stream)))) return fail();
  const params = new URLSearchParams({ origin });
  if (kind !== 'summary') {
    const limit = options.limit ?? (kind === 'streams' ? 20 : 100);
    if (!Number.isSafeInteger(limit) || limit < 1 || limit > (kind === 'streams' ? 50 : 100)) return fail();
    params.set('limit', String(limit));
  }
  if (kind === 'streams' && options.cursor != null) {
    if (!/^[A-Za-z0-9_=-]{1,1024}$/.test(options.cursor)) return fail();
    params.set('cursor', options.cursor);
  }
  if (kind === 'price-history') for (const [key, value] of [['after_sequence', options.after ?? 0], ['through_sequence', options.through]] as const) {
    if (value === undefined) continue;
    if (!Number.isSafeInteger(value) || value < 0) return fail();
    params.set(key, String(value));
  }
  return '/api/watchlist/' + subscription + '/streams' + (kind === 'streams' ? '' : '/' + stream + '/' + kind) + '?' + params;
}
export function trackingPathAllowed(method: string | undefined, path: string): boolean {
  if (method !== 'GET' || path.includes('#') || path.length > 1600) return false;
  const match = new RegExp('^/api/watchlist/(' + id + ')/streams(?:/(' + id + ')/(summary|price-history))?\\?(.+)$').exec(path);
  if (!match) return false;
  try {
    const params = new URLSearchParams(match[4]);
    const kind = (match[3] ?? 'streams') as 'streams' | 'summary' | 'price-history';
    return trackingPath(match[1], kind, params.get('origin') as EvidenceOrigin, match[2], { limit: params.has('limit') ? Number(params.get('limit')) : undefined, cursor: params.get('cursor'), after: params.has('after_sequence') ? Number(params.get('after_sequence')) : undefined, through: params.has('through_sequence') ? Number(params.get('through_sequence')) : undefined }) === path;
  } catch { return false; }
}
export const localTrackingOrigin = (origin: string): boolean => {
  try { const url = new URL(origin); return url.origin === origin && url.protocol === 'https:' && ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname) && !url.username && !url.password; } catch { return false; }
};
