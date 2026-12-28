import {defineConfig} from '@playwright/test';

// Runs against the isolated copy started by e2e/run.sh (http://localhost:3200).
export default defineConfig({
  testDir: './tests',
  globalSetup: './global-setup.ts',
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['github'], ['html', {open: 'never'}]] : [['list']],
  use: {
    baseURL: process.env.BASE_URL || 'http://localhost:3200',
    storageState: 'state/admin.json',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
});
