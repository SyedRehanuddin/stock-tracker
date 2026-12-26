export type TrackerMethod = 'GET' | 'POST' | 'PATCH' | 'DELETE';
const id = '[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}';
const code = '[A-Za-z0-9]{10,16}(?:-[A-Za-z0-9]{16})?';
const operations: [TrackerMethod, RegExp][] = [
  ['GET', /^\/api\/tracker\/products$/], ['POST', /^\/api\/tracker\/products$/],
  ['PATCH', new RegExp(`^/api/tracker/products/${id}$`, 'i')], ['DELETE', new RegExp(`^/api/tracker/products/${id}$`, 'i')],
  ['GET', new RegExp(`^/api/tracker/products/${id}/(?:history|details)$`, 'i')], ['POST', new RegExp(`^/api/tracker/products/${id}/share$`, 'i')], ['DELETE', new RegExp(`^/api/tracker/products/${id}/share$`, 'i')],
  ['GET', /^\/api\/tracker\/shared\/[A-Za-z0-9]{22}$/], ['POST', new RegExp(`^/api/tracker/products/${id}/check$`, 'i')],
  ['GET', new RegExp(`^/api/tracker/products/${id}/shops$`, 'i')], ['POST', new RegExp(`^/api/tracker/products/${id}/shops(?:/find)?$`, 'i')], ['DELETE', new RegExp(`^/api/tracker/products/${id}/shops/${code}$`, 'i')],
  ['GET', /^\/api\/tracker\/(?:updates|demo|bought)$/], ['POST', new RegExp(`^/api/tracker/products/${id}/bought$`, 'i')],
  ['PATCH', new RegExp(`^/api/tracker/bought/${id}$`, 'i')], ['DELETE', new RegExp(`^/api/tracker/bought/${id}$`, 'i')],
  ['POST', /^\/api\/tracker\/telegram\/(?:link|confirm)$/], ['DELETE', /^\/api\/tracker\/telegram$/],
  ['POST', /^\/api\/tracker\/email$/], ['DELETE', /^\/api\/tracker\/email$/],
  ['GET', /^\/api\/tracker\/cutouts\/[0-9a-f]{22}\.webp$/],
  ['GET', /^\/api\/tracker\/alerts$/], ['PATCH', /^\/api\/tracker\/alerts$/],
];
/** Shared by the browser client and the local server, so neither forwards anything else. */
export const trackerPathAllowed = (method: string | undefined, path: string) => operations.some(([verb, pattern]) => verb === method && pattern.test(path));
export const trackerProxyPattern = `^/api/tracker/(?:products(?:/[0-9a-fA-F-]{36}(?:/(?:history|details|check|share|bought|shops(?:/[A-Za-z0-9-]{4,33})?))?)?|bought(?:/[0-9a-fA-F-]{36})?|shared/[A-Za-z0-9]{22}|cutouts/[0-9a-f]{22}\\.webp|updates|demo|email|alerts|telegram(?:/(?:link|confirm))?)$`;
