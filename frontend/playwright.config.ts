import { defineConfig } from '@playwright/test'
import { E2E_PASSWORD, E2E_USER, STORAGE_STATE } from './e2e/session'

// End-to-end tests against the real backend serving the built frontend (`npm run build` first).
const PORT = Number(process.env.E2E_PORT ?? 8124)
const DB = `${process.env.TMPDIR ?? '/tmp'}/cnc-e2e-${process.pid}.json`

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  globalSetup: './e2e/global-setup.ts',
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    browserName: 'chromium',
    viewport: { width: 1280, height: 900 },
    // Logged in as E2E_USER (FR-017); tests of the login itself start without it.
    storageState: STORAGE_STATE,
  },
  webServer: {
    command:
      `rm -f ${DB} && cd ../backend && TINYDB_PATH=${DB} STATIC_DIR=../frontend/dist PORT=${PORT} ` +
      `AUTH_INITIAL_USERNAME=${E2E_USER} AUTH_INITIAL_PASSWORD=${E2E_PASSWORD} uv run python -m app`,
    url: `http://127.0.0.1:${PORT}/readyz`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
})
