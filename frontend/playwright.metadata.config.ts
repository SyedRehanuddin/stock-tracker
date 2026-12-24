import { defineConfig } from '@playwright/test';
import receipts from './playwright.receipts.config';
export default defineConfig({ ...receipts, testMatch: '**/metadata.https.spec.ts' });
