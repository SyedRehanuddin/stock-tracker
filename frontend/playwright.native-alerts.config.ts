import { defineConfig } from '@playwright/test';
import receipts from './playwright.receipts.config';
export default defineConfig({ ...receipts, testMatch:['**/native-alerts.https.spec.ts','**/clair-private.https.spec.ts','**/receipts.https.spec.ts'] });
