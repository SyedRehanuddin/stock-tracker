import { defineConfig } from '@playwright/test';
import privateConfig from './playwright.monitoring.config';
export default defineConfig({...privateConfig,testMatch:['**/controlled-recurring.https.spec.ts','**/monitoring.https.spec.ts','**/native-alerts.https.spec.ts']});
