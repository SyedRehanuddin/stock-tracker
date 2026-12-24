import type { Plugin } from 'vite';
export function privateEntryDenied(raw: string): boolean {
  let path = raw.split('?')[0];
  try { for (let n = 0; n < 3; n++) { const decoded = decodeURIComponent(path); if (decoded === path) break; path = decoded; } }
  catch { return true; }
  path = path.replaceAll('\\', '/').toLowerCase();
  return /^\/api\/(?:monitoring-private|notification-private)(?:\/|$)/.test(path) || /\/(?:clair-private(?:\.html|\/|$)|private-clair(?:\/|$))/.test(path);
}
export function clairIsolation(): Plugin {
  const guard = (server: { middlewares: { use: (callback: (req: { url?: string }, res: { statusCode: number; setHeader: (name: string, value: string) => void; end: (body: string) => void }, next: () => void) => void) => void } }) => {
    server.middlewares.use((req, res, next) => {
      if (!privateEntryDenied(req.url ?? '')) return next();
      res.statusCode = 403; res.setHeader('Cache-Control', 'no-store');
      res.end('Private entry requires the explicit local HTTPS application.');
    });
  };
  return { name: 'private-clair-isolation', configureServer: guard, configurePreviewServer: guard };
}
