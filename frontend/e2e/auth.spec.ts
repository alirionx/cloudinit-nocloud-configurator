import AxeBuilder from '@axe-core/playwright'
import { type Page, expect, test } from '@playwright/test'
import { E2E_PASSWORD, E2E_USER } from './session'
import { uniqueName } from './helpers'

// These tests start without the shared session of global-setup.ts.
test.use({ storageState: { cookies: [], origins: [] } })

async function logIn(page: Page, username: string, password: string) {
  await page.getByLabel('Username').fill(username)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Log in' }).click()
}

/** The error of the login form (Vuetify also marks field messages as alerts). */
const loginError = (page: Page) => page.getByRole('alert').filter({ hasText: /\S/ }).locator('.v-alert__content')

/** Log in on the login page and wait until the app is shown. */
async function logInFully(page: Page) {
  await page.goto('/login')
  await logIn(page, E2E_USER, E2E_PASSWORD)
  await expect(page.getByRole('heading', { name: 'Configurations' })).toBeVisible()
}

/** A username unique to this test run (lowercase, FR-018 rules). */
function uniqueUser(prefix: string): string {
  return uniqueName(prefix).toLowerCase().replace(/[^a-z0-9]/g, '-')
}

test('FR-017: without a session, the start page shows the login page', async ({ page, request }) => {
  expect((await request.get('/api/configurations')).status()).toBe(401)
  await page.goto('/')
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('navigation', { name: 'Main navigation' })).toHaveCount(0)
  await logIn(page, E2E_USER, E2E_PASSWORD)
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByRole('heading', { name: 'Configurations' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Main navigation' })).toContainText(E2E_USER)
})

test('FR-017: a deep link is shown after login', async ({ page }) => {
  await page.goto('/configurations/new')
  await expect(page).toHaveURL(/\/login\?redirect=/)
  await logIn(page, E2E_USER.toUpperCase(), E2E_PASSWORD)
  await expect(page).toHaveURL(/\/configurations\/new$/)
  await expect(page.getByLabel('Configuration name')).toHaveValue('New configuration')
})

test('FR-017: wrong credentials show an error and no session', async ({ page }) => {
  await page.goto('/login')
  await logIn(page, E2E_USER, 'wrong-password-1')
  await expect(loginError(page)).toHaveText('Invalid username or password.')
  await expect(page).toHaveURL(/\/login$/)
})

test('FR-017: logging out ends the session', async ({ page, context }) => {
  await logInFully(page)
  const cookie = (await context.cookies()).find((c) => c.name === 'cnc_session')!
  expect(cookie.httpOnly).toBe(true)
  expect(cookie.sameSite).toBe('Strict')

  await page.getByRole('button', { name: 'Log out' }).click()
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('status')).toContainText('You have been logged out.')
  // The old cookie value no longer works.
  await context.addCookies([cookie])
  expect((await page.request.get('/api/configurations')).status()).toBe(401)
})

test('FR-017: unsaved changes survive an expired session', async ({ page, context }) => {
  await logInFully(page)
  await page.goto('/configurations/new')
  const name = uniqueName('Expired session')
  await page.getByLabel('Configuration name').fill(name)

  await context.clearCookies() // the session expires
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('Session expired')
  await expect(dialog.getByLabel('Username')).toHaveValue(E2E_USER)
  await dialog.getByLabel('Password', { exact: true }).fill(E2E_PASSWORD)
  await dialog.getByRole('button', { name: 'Log in' }).click()

  // The save is repeated after the login: nothing was lost.
  await expect(page).toHaveURL(/\/configurations\/[0-9a-f-]{36}$/)
  const id = page.url().split('/').pop()
  const stored = await (await page.request.get(`/api/configurations/${id}`)).json()
  expect(stored.name).toBe(name)
})

test('FR-018: add a user, log in as that user, set the password and delete the user', async ({ page, browser }) => {
  const username = uniqueUser('bob')
  await logInFully(page)
  await page.getByRole('link', { name: 'Users' }).click()
  await expect(page.getByRole('heading', { name: 'Users' })).toBeVisible()
  // Nobody can delete themselves.
  await expect(page.getByRole('button', { name: 'You cannot delete yourself' })).toBeDisabled()

  await page.getByRole('button', { name: 'Add user' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Username').fill(username)
  await dialog.getByLabel('Password', { exact: true }).fill('short')
  await dialog.getByLabel('Repeat password').fill('short')
  await dialog.getByRole('button', { name: 'Add' }).click()
  await expect(dialog).toContainText('at least 12 characters')
  await dialog.getByLabel('Password', { exact: true }).fill('bob-password-123')
  await dialog.getByLabel('Repeat password').fill('bob-password-123')
  await dialog.getByRole('button', { name: 'Add' }).click()
  await expect(page.locator('tbody')).toContainText(username)

  // The new user can log in in another browser.
  const other = await browser.newPage({ storageState: { cookies: [], origins: [] } })
  await other.goto('/login')
  await logIn(other, username, 'bob-password-123')
  await expect(other.getByRole('heading', { name: 'Configurations' })).toBeVisible()

  // A new password logs the user out everywhere.
  await page.getByRole('button', { name: `Set password of ${username}` }).click()
  await dialog.getByLabel('Password', { exact: true }).fill('new-bob-password')
  await dialog.getByLabel('Repeat password').fill('new-bob-password')
  await dialog.getByRole('button', { name: 'Set password' }).click()
  await expect(page.getByText(`Password of "${username}" set.`)).toBeVisible()
  expect((await other.request.get('/api/configurations')).status()).toBe(401)

  await page.getByRole('button', { name: `Delete ${username}` }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
  await expect(page.locator('tbody')).not.toContainText(username)
  await other.goto('/login')
  await logIn(other, username, 'new-bob-password')
  await expect(loginError(other)).toHaveText('Invalid username or password.')
  await other.close()
})

for (const theme of ['light', 'dark'] as const) {
  test(`FR-017, FR-018, NFR-013: login and user list meet WCAG 2.1 AA contrast in the ${theme} theme`, async ({
    page,
  }) => {
    await page.addInitScript((name) => localStorage.setItem('cnc-theme', name), theme)
    const check = async () => {
      await page.waitForLoadState('networkidle')
      await page.waitForTimeout(500) // let transitions finish
      const results = await new AxeBuilder({ page }).withTags(['wcag2aa']).withRules(['color-contrast']).analyze()
      const violations = results.violations.flatMap((v) => v.nodes.map((n) => `${n.target}: ${n.failureSummary}`))
      expect(violations, violations.join('\n')).toEqual([])
    }
    await page.goto('/login')
    await logIn(page, E2E_USER, 'wrong-password-1') // the error message is checked too
    await expect(loginError(page)).toBeVisible()
    await check()
    await logIn(page, E2E_USER, E2E_PASSWORD)
    await expect(page.getByRole('heading', { name: 'Configurations' })).toBeVisible()
    await page.goto('/users')
    await expect(page.locator('tbody')).toContainText(E2E_USER)
    await check()
  })
}
