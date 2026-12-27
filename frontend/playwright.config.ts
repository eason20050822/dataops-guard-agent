import { defineConfig, devices } from '@playwright/test'
import { existsSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { randomUUID } from 'node:crypto'

const root = fileURLToPath(new URL('../', import.meta.url))
const exe = join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const python = existsSync(exe) ? JSON.stringify(exe.replaceAll('\\', '/')) : 'python'
const uiPort = Number(process.env.PLAYWRIGHT_PORT || 4187)
const apiPort = Number(process.env.DATAOPS_E2E_PORT || 8087)
const baseURL = 'http://127.0.0.1:' + uiPort

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  outputDir: resolve(root, '.local', 'playwright-' + uiPort),
  timeout: 45000,
  expect: { timeout: 9000 },
  retries: 0,
  reporter: [['list']],
  use: {
    ...devices['Desktop Chrome'],
    baseURL,
    viewport: { width: 1440, height: 960 },
    locale: 'zh-CN',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  webServer: [
    {
      cwd: root,
      command: python + ' -m uvicorn backend.main:app --host 127.0.0.1 --port ' + apiPort,
      url: 'http://127.0.0.1:' + apiPort + '/api/health',
      reuseExistingServer: false,
      timeout: 45000,
      env: {
        DATAOPS_LLM_MODE: 'local',
        DATAOPS_API_KEY: '',
        DATAOPS_DATA_DIR: resolve(root, '.local', 'e2e-' + randomUUID()),
        PYTHONUTF8: '1',
      },
    },
    {
      command: 'npm run preview -- --port ' + uiPort,
      url: baseURL,
      reuseExistingServer: false,
      timeout: 45000,
    },
  ],
})
