import { alertPathAllowed } from '../src/lib/alert-paths.ts';
import { accountSecurityPathAllowed } from '../src/lib/account-security.ts';
import { recoveryPathAllowed } from '../src/lib/account-recovery-paths.ts';
import { randomBytes } from 'node:crypto';
import type { Plugin } from 'vite';
import { trackingPathAllowed } from '../src/lib/tracking-paths.ts';
import { trackerPathAllowed } from '../src/lib/tracker-paths.ts';
import { watchlistPathAllowed } from '../src/lib/watchlist-paths.ts';

export const noncePlaceholder = '__STOCKTRACKER_RESPONSE_NONCE__';
// Shared by the Vite proxy and method guard. No CRUD, arbitrary query or owner override.
export const dashboardProxyPattern = '^/api/watchlist(?:/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}/(?:latest-check|(?:history|events)\\?limit=6))?$';
export function dashboardProxyAllowed(method: string | undefined, path: string): boolean {
  return method === 'GET' && new RegExp(dashboardProxyPattern).test(path);
}

export function parseLocalHttps(env: Record<string, string | undefined>) {
  if (env.STOCKTRACKER_HTTPS !== '1') return null;
  const origin = env.STOCKTRACKER_HTTPS_ORIGIN ?? 'https://localhost:5173';
  let parsed: URL;
  try { parsed = new URL(origin); } catch { throw new Error('Local HTTPS origin is invalid.'); }
  const port = Number(parsed.port || 443);
  const backendPort = Number(env.STOCKTRACKER_BACKEND_PORT ?? '8000');
  if (parsed.protocol !== 'https:' || parsed.hostname !== 'localhost' || parsed.origin !== origin ||
      parsed.pathname !== '/' || parsed.search || parsed.hash || parsed.username || parsed.password ||
      !Number.isInteger(port) || port < 1024 || port > 65535 ||
      !Number.isInteger(backendPort) || backendPort < 1024 || backendPort > 65535)
    throw new Error('Local HTTPS requires an exact localhost origin and valid local ports.');
  return { origin, port, backendPort };
}

export function localHostAllowed(headers: Record<string, string | string[] | undefined>, expectedHost: string): boolean {
  const values = [headers.host, headers[':authority']].filter(value => value !== undefined);
  return values.length > 0 && values.every(value => typeof value === 'string' && value === expectedHost);
}

export function securityHeaders(nonce: string, origin: string): Record<string, string> {
  return {
    'Content-Security-Policy': [
      "default-src 'self'", `script-src 'self' 'nonce-${nonce}'`,
      `style-src 'self' 'nonce-${nonce}'`, "img-src 'self' data: https://m.media-amazon.com https://images-eu.ssl-images-amazon.com", "font-src 'self'",
      `connect-src 'self' ${origin.replace('https:', 'wss:')}`,
      "object-src 'none'", "base-uri 'none'", "frame-ancestors 'none'", "form-action 'self'",
    ].join('; '),
    'Referrer-Policy': 'same-origin',
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Cache-Control': 'no-store',
  };
}

/** Dev-only nonce replacement: Vite ends its transformed HTML in one response chunk. */
export function localSecurity(origin: string): Plugin {
  const expectedHost = new URL(origin).host;
  return {
    name: 'stocktracker-local-security',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        if (!localHostAllowed(req.headers, expectedHost)) {
          res.writeHead(421, { 'Content-Type': 'text/plain', 'Cache-Control': 'no-store' });
          res.end('Unexpected local HTTPS host.');
          return;
        }
        if (req.url?.startsWith('/api/auth/') && req.url !== '/api/auth/me' && !accountSecurityPathAllowed(req.method, req.url)) {
          res.writeHead(404, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
          res.end('{"detail":"This account operation is not enabled."}');
          return;
        }
        if (req.url?.startsWith('/api/browser/auth/') && !(req.method === 'GET' && req.url === '/api/browser/auth/csrf') && !(req.method === 'POST' && ['/api/browser/auth/register', '/api/browser/auth/login', '/api/browser/auth/logout'].includes(req.url)) && !recoveryPathAllowed(req.method, req.url)) {
          res.writeHead(404, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
          res.end('{"detail":"This account operation is not enabled."}');
          return;
        }
        if (req.url?.startsWith('/api/watchlist') && !dashboardProxyAllowed(req.method, req.url) && !trackingPathAllowed(req.method, req.url) && !alertPathAllowed(req.method, req.url) && !watchlistPathAllowed(req.method, req.url)) {
          const status = req.method === 'GET' ? 404 : 405;
          res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', ...(status === 405 ? { Allow: 'GET' } : {}) });
          res.end('{"detail":"This dashboard operation is not enabled."}');
          return;
        }
        if (req.url?.startsWith('/api/tracker') && !trackerPathAllowed(req.method, req.url)) {
          res.writeHead(404, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
          res.end('{"detail":"This action is not available."}');
          return;
        }
        const nonce = randomBytes(24).toString('base64');
        for (const [key, value] of Object.entries(securityHeaders(nonce, origin))) res.setHeader(key, value);
        const originalEnd = res.end;
        res.end = ((...args: unknown[]) => {
          if (String(res.getHeader('Content-Type')).includes('text/html') &&
              (typeof args[0] === 'string' || Buffer.isBuffer(args[0]))) {
            const html = String(args[0]).replaceAll(noncePlaceholder, nonce);
            res.removeHeader('Content-Length');
            res.removeHeader('ETag');
            args[0] = html;
          }
          return Reflect.apply(originalEnd, res, args);
        }) as typeof res.end;
        next();
      });
    },
  };
}
