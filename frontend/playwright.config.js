import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  outputDir: 'node_modules/.playwright-results',
  use: {
    channel: 'chrome',
    baseURL: 'http://127.0.0.1:4173',
    viewport: { width: 1440, height: 960 },
  },
  workers: 1,
  timeout: 120000,
  expect: { timeout: 15000 },
})
