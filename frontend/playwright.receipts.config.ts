import { defineConfig } from '@playwright/test';
import privateConfig from './playwright.clair.config';
export default defineConfig({
  ...privateConfig,
  testMatch: ['**/clair-private.https.spec.ts','**/receipts.https.spec.ts'],
  use: {...privateConfig.use,baseURL:'https://localhost:8445'},
  webServer: [
    {command:'..\\.venv\\Scripts\\python.exe -B ..\\tools\\clair_private_server.py --target test --port 8445',port:8445,reuseExistingServer:false,timeout:30000},
    {command:'npm run dev -- --port 5176',port:5176,reuseExistingServer:false,timeout:30000},
  ],
});
