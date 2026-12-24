import { defineConfig } from '@playwright/test';
export default defineConfig({
  testDir: './tests', testMatch: '**/clair-private.https.spec.ts', workers: 1, retries: 0, forbidOnly: true,
  use: { baseURL: 'https://localhost:8443', channel: 'msedge', viewport: { width: 1440, height: 1000 }, screenshot: 'off', trace: 'off', video: 'off' },
  webServer: [
    { command: '..\\.venv\\Scripts\\python.exe -B ..\\tools\\clair_private_server.py --target test --port 8443', port: 8443, reuseExistingServer: false, timeout: 30000 },
    { command: 'npm run dev -- --port 5176', port: 5176, reuseExistingServer: false, timeout: 30000 },
  ],
});
