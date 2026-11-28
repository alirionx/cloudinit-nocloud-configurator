import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api } from '../api/client'
import { COOKIE_NOT_STORED, auth, closeLoginDialog, ensureSession, login, safeRedirect } from './auth'

type Reply = { status: number; body?: unknown }

/** fetch stub answering from a queue per URL; records all calls. */
function stubFetch(replies: Record<string, Reply[]>) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? 'GET'} ${url}`)
      const reply = replies[url]?.shift()
      if (!reply) throw new Error(`unexpected request ${url}`)
      return new Response(reply.body === undefined ? null : JSON.stringify(reply.body), { status: reply.status })
    }),
  )
  return calls
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0))

beforeEach(() => {
  Object.assign(auth, { loaded: true, enabled: true, username: 'alice', dialogOpen: false, lastUsername: 'alice' })
})

afterEach(() => {
  if (auth.dialogOpen) closeLoginDialog(false)
  vi.unstubAllGlobals()
})

describe('FR-017: expired session while working', () => {
  it('opens the login dialog and repeats the request after login', async () => {
    const calls = stubFetch({ '/api/configurations': [{ status: 401 }, { status: 200, body: [] }] })
    const result = api.list()
    await flush()
    expect(auth.dialogOpen).toBe(true)
    expect(auth.username).toBeNull()

    closeLoginDialog(true)
    await expect(result).resolves.toEqual([])
    expect(calls).toEqual(['GET /api/configurations', 'GET /api/configurations'])
    expect(auth.dialogOpen).toBe(false)
  })

  it('lets concurrent requests wait for the same dialog', async () => {
    stubFetch({
      '/api/configurations': [{ status: 401 }, { status: 200, body: [] }],
      '/api/defaults': [{ status: 401 }, { status: 200, body: {} }],
    })
    const first = api.list()
    const second = api.defaults()
    await flush()
    closeLoginDialog(true)
    await expect(Promise.all([first, second])).resolves.toEqual([[], {}])
  })

  it('fails the request with 401 when the dialog is cancelled', async () => {
    stubFetch({ '/api/configurations': [{ status: 401, body: { detail: 'Not authenticated.' } }] })
    const result = api.list()
    await flush()
    closeLoginDialog(false)
    await expect(result).rejects.toMatchObject({ status: 401, message: 'Not authenticated.' })
  })

  it('repeats a request only once', async () => {
    const calls = stubFetch({ '/api/configurations': [{ status: 401 }, { status: 401, body: { detail: 'x' } }] })
    const result = api.list()
    await flush()
    closeLoginDialog(true)
    await expect(result).rejects.toBeInstanceOf(ApiError)
    expect(calls).toHaveLength(2)
  })

  it('does not open the dialog for a failed login', async () => {
    stubFetch({ '/api/auth/login': [{ status: 401, body: { detail: 'Invalid username or password.' } }] })
    await expect(login('alice', 'wrong')).rejects.toThrow('Invalid username or password.')
    expect(auth.dialogOpen).toBe(false)
  })

  it('does not open the dialog when authentication is disabled', async () => {
    auth.enabled = false
    stubFetch({ '/api/configurations': [{ status: 401, body: { detail: 'x' } }] })
    await expect(api.list()).rejects.toMatchObject({ status: 401 })
    expect(auth.dialogOpen).toBe(false)
  })

  it('asks for a login before the download link if the session expired', async () => {
    stubFetch({ '/api/auth/session': [{ status: 200, body: { auth_enabled: true, username: null } }] })
    const result = ensureSession()
    await flush()
    expect(auth.dialogOpen).toBe(true)
    closeLoginDialog(true)
    await expect(result).resolves.toBe(true)
  })
})

describe('FR-017: login', () => {
  it('loads the session after a successful login', async () => {
    auth.username = null
    stubFetch({
      '/api/auth/login': [{ status: 204 }],
      '/api/auth/session': [{ status: 200, body: { auth_enabled: true, username: 'bob' } }],
    })
    await login('Bob', 'bob-password-123')
    expect(auth.username).toBe('bob')
    expect(auth.lastUsername).toBe('bob')
  })

  it('says so when the browser did not store the cookie', async () => {
    auth.username = null
    stubFetch({
      '/api/auth/login': [{ status: 204 }],
      '/api/auth/session': [{ status: 200, body: { auth_enabled: true, username: null } }],
    })
    await expect(login('bob', 'bob-password-123')).rejects.toThrow(COOKIE_NOT_STORED)
    expect(COOKIE_NOT_STORED).toContain('AUTH_COOKIE_SECURE')
  })
})

describe('FR-017: return to the requested page after login', () => {
  it.each([
    ['/configurations/abc', '/configurations/abc'],
    ['/users?x=1', '/users?x=1'],
    ['https://evil.example', '/'],
    ['//evil.example', '/'],
    ['/\\evil.example', '/'],
    ['/login?redirect=/x', '/'],
    [undefined, '/'],
    [['/a'], '/'],
  ])('%s -> %s', (value, expected) => {
    expect(safeRedirect(value)).toBe(expected)
  })
})

describe('FR-020: OpenID Connect', () => {
  it('logout returns the end-session URL of the provider', async () => {
    stubFetch({ '/api/auth/logout': [{ status: 200, body: { end_session_url: 'https://idp/logout?x=1' } }] })
    const { logout } = await import('./auth')
    await expect(logout()).resolves.toBe('https://idp/logout?x=1')
    expect(auth.username).toBeNull()
  })

  it('signs in via a popup that reports back', async () => {
    const popup = { closed: false }
    const open = vi.fn(() => popup)
    vi.stubGlobal('open', open)
    stubFetch({
      '/api/auth/session': [{ status: 200, body: { auth_enabled: true, username: 'alice', kind: 'oidc', oidc_label: 'SSO' } }],
    })
    const { loginWithOidcPopup, OIDC_DONE_MESSAGE } = await import('./auth')
    const result = loginWithOidcPopup()
    expect(open).toHaveBeenCalledWith('/api/auth/oidc/login?redirect=%2Foidc-done', 'cnc-oidc', expect.any(String))
    // Messages from other origins are ignored.
    window.dispatchEvent(new MessageEvent('message', { data: OIDC_DONE_MESSAGE, origin: 'https://evil.example' }))
    window.dispatchEvent(new MessageEvent('message', { data: OIDC_DONE_MESSAGE, origin: window.location.origin }))
    await expect(result).resolves.toBeUndefined()
    expect(auth.kind).toBe('oidc')
  })

  it('reports a blocked popup', async () => {
    vi.stubGlobal('open', vi.fn(() => null))
    const { loginWithOidcPopup, POPUP_BLOCKED } = await import('./auth')
    await expect(loginWithOidcPopup()).rejects.toThrow(POPUP_BLOCKED)
  })

  it('reports a popup closed without sign-in', async () => {
    vi.useFakeTimers()
    const popup = { closed: false }
    vi.stubGlobal('open', vi.fn(() => popup))
    const { loginWithOidcPopup, POPUP_CLOSED } = await import('./auth')
    const result = loginWithOidcPopup()
    popup.closed = true
    vi.advanceTimersByTime(600)
    await expect(result).rejects.toThrow(POPUP_CLOSED)
    vi.useRealTimers()
  })
})
