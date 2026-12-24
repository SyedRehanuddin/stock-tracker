import { clairIsolation } from './dev/clair-isolation.ts';
import { alertProxyPattern } from './src/lib/alert-paths.ts';
import { accountSecurityProxyPattern } from './src/lib/account-security.ts';
import { recoveryProxyPattern } from './src/lib/account-recovery-paths.ts';
import { fileURLToPath } from 'node:url';
import { readFileSync } from 'node:fs';
import { Agent } from 'node:https';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';
import type { ProxyOptions } from 'vite';
import { dashboardProxyPattern, localSecurity, noncePlaceholder, parseLocalHttps } from './dev/local-https.ts';
import { trackingProxyPattern } from './src/lib/tracking-paths.ts';
import { trackerProxyPattern } from './src/lib/tracker-paths.ts';
import { watchlistProxyPattern } from './src/lib/watchlist-paths.ts';

const local = parseLocalHttps(process.env);
const privateRoot = new URL('../.local-operations/day21/', import.meta.url);
const material = (name: string) => readFileSync(new URL(name, privateRoot));
const upstream = local ? `https://127.0.0.1:${local.backendPort}` : 'http://127.0.0.1:8000';
const proxy: ProxyOptions = {
  target: upstream, changeOrigin: false, xfwd: false, secure: true,
  ...(local ? { agent: new Agent({ ca: material('ca.cert.pem') }) } : {}),
  configure(server) {
    server.on('proxyReq', request => {
      for (const name of request.getHeaderNames())
        if (name === 'forwarded' || name === 'x-real-ip' || name.startsWith('x-forwarded-')) request.removeHeader(name);
    });
  },
};

export default defineConfig(({ mode, command }) => ({
  build: mode === 'clair-private' && command === 'build'
    ? { outDir: fileURLToPath(new URL('../.local-operations/clair-ui/dist', import.meta.url)), emptyOutDir: false, rollupOptions: { input: fileURLToPath(new URL('clair-private.html', import.meta.url)) } }
    : { rollupOptions: { input: fileURLToPath(new URL('index.html', import.meta.url)) } },
  plugins: [clairIsolation(), react(), ...(local ? [localSecurity(local.origin)] : [])],
  ...(local ? { html: { cspNonce: noncePlaceholder } } : {}),
  server: {
    host: local ? 'localhost' : '127.0.0.1', port: local?.port ?? 5173, strictPort: true,
    cors: false, allowedHosts: ['localhost'],
    ...(local ? { https: { key: material('server.key.pem'), cert: material('server.cert.pem') } } : {}),
    fs: { strict: true, allow: [fileURLToPath(new URL('.', import.meta.url))] },
    proxy: {
      '^/health$': proxy,
      '^/api/mock-catalog$': proxy,
      '^/api/live-prices(?:/remove)?$': proxy,
      ...(local ? {
        [dashboardProxyPattern]: proxy,
        [watchlistProxyPattern]: proxy,
        [trackingProxyPattern]: proxy,
        [trackerProxyPattern]: proxy,
        [alertProxyPattern]: proxy,
        '^/api/browser/auth/(csrf|register|login|logout)$': proxy,
        '^/api/auth/me$': proxy,
        [accountSecurityProxyPattern]: proxy,
        [recoveryProxyPattern]: proxy,
      } : {}),
    },
  },
  test: { include: ['tests/**/*.test.ts'], environment: 'node' },
}));
