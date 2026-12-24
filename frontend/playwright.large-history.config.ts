import {defineConfig} from '@playwright/test';
import receipts from './playwright.receipts.config';
export default defineConfig({...receipts,testMatch:'**/large-history.https.spec.ts',workers:1,retries:0});
