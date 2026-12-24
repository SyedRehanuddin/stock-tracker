import { defineConfig } from '@playwright/test';
import privateConfig from './playwright.receipts.config';

// One serial private-server run, without repeating overlapping historical suites.
export default defineConfig({ ...privateConfig, testMatch: [
  '**/clair-private.https.spec.ts', '**/receipts.https.spec.ts',
  '**/native-alerts.https.spec.ts', '**/monitoring.https.spec.ts',
  '**/controlled-recurring.https.spec.ts', '**/delivery-controls.https.spec.ts',
  '**/large-history.https.spec.ts', '**/application-acceptance.https.spec.ts',
] });
