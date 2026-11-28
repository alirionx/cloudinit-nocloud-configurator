import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApp, nextTick } from 'vue'
import App from './App.vue'
import { auth } from './composables/auth'
import { createAppVuetify } from './plugins/vuetify'
import { createAppRouter } from './router'

type State = { auth_enabled: boolean; username: string | null; kind?: string | null; oidc_label?: string | null }

/** fetch stub: the session state, and empty lists for everything else. */
function stubSession(state: State) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      if (url === '/api/auth/session') return new Response(JSON.stringify(state), { status: 200 })
      return new Response('[]', { status: 200 })
    }),
  )
}

async function start(path: string) {
  window.history.replaceState(null, '', path)
  const router = createAppRouter()
  const root = document.createElement('div')
  document.body.appendChild(root)
  const app = createApp(App).use(createAppVuetify()).use(router)
  await router.isReady()
  app.mount(root)
  await nextTick()
  return { router, root, unmount: () => app.unmount() }
}

beforeEach(() => {
  Object.assign(auth, { loaded: false, enabled: false, username: null, dialogOpen: false, lastUsername: '' })
})

afterEach(() => {
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('FR-017: without a session, pages lead to the login page', () => {
  it('redirects a deep link to the login page and keeps the target', async () => {
    stubSession({ auth_enabled: true, username: null })
    const { router, root, unmount } = await start('/configurations/new')
    expect(router.currentRoute.value.name).toBe('login')
    expect(router.currentRoute.value.query.redirect).toBe('/configurations/new')
    // UI-03: the login page is shown without the navigation.
    expect(root.querySelector('[aria-label="Main navigation"]')).toBeNull()
    unmount()
  })

  it('shows the user, logout and the user list when logged in', async () => {
    stubSession({ auth_enabled: true, username: 'alice' })
    const { router, root, unmount } = await start('/')
    expect(router.currentRoute.value.name).toBe('list')
    const nav = root.querySelector('[aria-label="Main navigation"]')!
    expect(nav.textContent).toContain('alice')
    expect(nav.textContent).toContain('Log out')
    expect(nav.textContent).toContain('Users')
    await router.push('/login')
    expect(router.currentRoute.value.name).toBe('list') // already logged in
    unmount()
  })
})

describe('FR-019: authentication disabled', () => {
  it('shows neither the login page nor the user list', async () => {
    stubSession({ auth_enabled: false, username: null })
    const { router, root, unmount } = await start('/login')
    expect(router.currentRoute.value.name).toBe('list')
    await router.push('/users')
    expect(router.currentRoute.value.name).toBe('list')
    const nav = root.querySelector('[aria-label="Main navigation"]')!
    expect(nav.textContent).toContain('Configurations')
    expect(nav.textContent).not.toContain('Users')
    expect(nav.textContent).not.toContain('Log out')
    unmount()
  })
})

describe('FR-020: OpenID Connect on the login page', () => {
  it('shows the button below the local form, with the requested page as target', async () => {
    stubSession({ auth_enabled: true, username: null, kind: null, oidc_label: 'Sign in with Keycloak' })
    const { root, unmount } = await start('/configurations/abc')
    await nextTick()
    const button = [...root.querySelectorAll('a')].find((a) => a.textContent?.includes('Sign in with Keycloak'))!
    expect(button.getAttribute('href')).toBe('/api/auth/oidc/login?redirect=%2Fconfigurations%2Fabc')
    expect(root.querySelector('input[autocomplete="current-password"]')).not.toBeNull()
    unmount()
  })

  it('shows no button without OpenID Connect', async () => {
    stubSession({ auth_enabled: true, username: null, kind: null, oidc_label: null })
    const { root, unmount } = await start('/login')
    await nextTick()
    expect(root.textContent).not.toContain('Sign in with')
    unmount()
  })

  it.each([
    ['oidc_denied', 'none of the allowed groups'],
    ['oidc_cancelled', 'was cancelled'],
    ['oidc_failed', 'failed'],
  ])('explains ?error=%s', async (error, text) => {
    stubSession({ auth_enabled: true, username: null, kind: null, oidc_label: 'SSO' })
    const { root, unmount } = await start(`/login?error=${error}`)
    await nextTick()
    expect(root.querySelector('[role="alert"]')?.textContent).toContain(text)
    unmount()
  })

  it('marks an OIDC user in the navigation', async () => {
    stubSession({ auth_enabled: true, username: 'alice', kind: 'oidc', oidc_label: 'SSO' })
    const { root, unmount } = await start('/')
    expect(root.querySelector('[aria-label="Main navigation"]')!.textContent).toContain('Signed in via OIDC')
    unmount()
  })
})
