// FR-017: log in once as the initial user (FR-019) and share the session with all tests.
import { type FullConfig, request } from '@playwright/test'
import { E2E_PASSWORD, E2E_USER, STORAGE_STATE } from './session'

export default async function globalSetup(config: FullConfig) {
  const baseURL = config.projects[0].use.baseURL
  const context = await request.newContext({ baseURL })
  const response = await context.post('/api/auth/login', { data: { username: E2E_USER, password: E2E_PASSWORD } })
  if (response.status() !== 204) throw new Error(`login failed: HTTP ${response.status()}`)
  await context.storageState({ path: STORAGE_STATE })
  await context.dispose()
}
