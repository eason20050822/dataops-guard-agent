import { defineConfig } from '@playwright/test'

// No webServer fixture: this suite must work with neither Python nor a file server.
export default defineConfig({
  testDir: './offline',
  outputDir: '../.local/playwright-offline',
  preserveOutput: 'failures-only',
  reporter: 'list',
  timeout: 30000,
  expect: { timeout: 8000 },
  workers: 1,
  use: {
    offline: true,
    serviceWorkers: 'block',
    locale: 'zh-CN',
    viewport: { width: 1440, height: 960 },
    screenshot: 'only-on-failure',
  },
})
