/** Exact Day 23 operations. No queries, owner overrides or provider execution. */
const uuid = '[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}';
export const watchlistProxyPattern = `^/api/watchlist(?:/amazon|/${uuid}(?:/tracking)?)?$`;
export function watchlistPathAllowed(method: string | undefined, path: string): boolean {
  if (path === '/api/watchlist') return method === 'GET' || method === 'POST';
  if (path === '/api/watchlist/amazon') return method === 'POST';
  if (new RegExp(`^/api/watchlist/${uuid}/tracking$`, 'i').test(path)) return method === 'GET' || method === 'PATCH';
  return (method === 'PATCH' || method === 'DELETE') && new RegExp(`^/api/watchlist/${uuid}$`, 'i').test(path);
}
