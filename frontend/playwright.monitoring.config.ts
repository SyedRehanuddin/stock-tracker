import { defineConfig } from '@playwright/test';
import privateConfig from './playwright.receipts.config';
export default defineConfig({...privateConfig,testMatch:['**/monitoring.https.spec.ts','**/native-alerts.https.spec.ts','**/clair-private.https.spec.ts','**/receipts.https.spec.ts']});
