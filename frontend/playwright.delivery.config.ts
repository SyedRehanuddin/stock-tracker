import { defineConfig } from '@playwright/test';
import privateConfig from './playwright.monitoring.config';
export default defineConfig({...privateConfig,testMatch:['**/delivery-controls.https.spec.ts']});
