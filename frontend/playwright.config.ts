import { defineConfig } from '@playwright/test';

/** The public pages, the demo and the signed-in pages with a pretend server. Run: npm run test:e2e */
export default defineConfig({
  testDir: './tests', testMatch: ['site.spec.ts', 'awkward.spec.ts', 'details.spec.ts', 'shared.spec.ts', 'bought.spec.ts', 'two-shops.spec.ts'], workers: 2, fullyParallel: true,
  use: { baseURL: 'http://127.0.0.1:5176', channel: 'msedge', viewport: { width: 1440, height: 900 }, screenshot: 'only-on-failure' },
  webServer: { command: 'npm run dev -- --port 5176', url: 'http://127.0.0.1:5176', reuseExistingServer: false },
});
