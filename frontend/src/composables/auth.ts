// FR-017 to FR-020: session state shared by the whole app, login and logout, and the
// login dialog that appears in place when a session expires while working.
import { reactive } from 'vue'
import { ApiError, authApi, onUnauthorized } from '../api/client'

export const COOKIE_NOT_STORED =
  'Logged in, but the browser did not store the session cookie. Open the app via HTTPS, ' +
  'or set AUTH_COOKIE_SECURE=false on the server to use plain HTTP.'

export const auth = reactive({
  /** The session state was loaded from the backend at least once. */
  loaded: false,
  enabled: false,
  username: null as string | null,
  /** FR-020: how the current user signed in. */
  kind: null as 'local' | 'oidc' | null,
  /** FR-020: text of the OpenID Connect button; null without OpenID Connect. */
  oidcLabel: null as string | null,
  /** The login dialog for an expired session is open (UI-03). */
  dialogOpen: false,
  /** Username shown in the dialog: the user whose session expired. */
  lastUsername: '',
})

export const loggedIn = () => !auth.enabled || auth.username !== null

export async function loadSession(): Promise<void> {
  const state = await authApi.session()
  auth.enabled = state.auth_enabled
  auth.username = state.username
  auth.kind = state.kind
  auth.oidcLabel = state.oidc_label
  if (state.username) auth.lastUsername = state.username
  auth.loaded = true
}

/** Log in; throws an ApiError with the backend's message, or if no cookie was stored. */
export async function login(username: string, password: string): Promise<void> {
  await authApi.login(username, password)
  await loadSession()
  if (auth.username === null) throw new ApiError(0, COOKIE_NOT_STORED)
}

/** Returns the provider's end-session URL for an OIDC session (FR-020), else null. */
export async function logout(): Promise<string | null> {
  const { end_session_url } = await authApi.logout()
  auth.username = null
  auth.kind = null
  return end_session_url
}

// --- OpenID Connect in a popup (FR-020) -----------------------------------------------

/** The page the popup returns to after the provider; it reports back and closes. */
export const OIDC_DONE_PATH = '/oidc-done'
export const OIDC_DONE_MESSAGE = 'cnc-oidc-done'
export const POPUP_BLOCKED =
  'The browser blocked the sign-in window. Allow pop-ups for this page, or log in with username and password.'
export const POPUP_CLOSED = 'The sign-in window was closed before the sign-in finished.'

/**
 * Sign in at the provider without leaving the page, so unsaved changes are kept (used by the
 * login dialog). Resolves when the popup reports back and a session exists.
 */
export function loginWithOidcPopup(): Promise<void> {
  const popup = window.open(authApi.oidcLoginUrl(OIDC_DONE_PATH), 'cnc-oidc', 'popup,width=520,height=720')
  if (!popup) return Promise.reject(new Error(POPUP_BLOCKED))
  return new Promise((resolve, reject) => {
    const done = () => {
      window.removeEventListener('message', onMessage)
      clearInterval(watch)
    }
    const onMessage = async (event: MessageEvent) => {
      if (event.origin !== window.location.origin || event.data !== OIDC_DONE_MESSAGE) return
      done()
      await loadSession()
      if (auth.username) resolve()
      else reject(new Error('Sign-in with your identity provider failed.'))
    }
    // Closed without reporting back (cancelled, or the sign-in failed in the popup).
    const watch = setInterval(() => {
      if (popup.closed) {
        done()
        reject(new Error(POPUP_CLOSED))
      }
    }, 500)
    window.addEventListener('message', onMessage)
  })
}

// --- Login dialog for expired sessions -------------------------------------------------

/** All requests that ran into a 401 wait for the same dialog. */
let waiting: Promise<boolean> | null = null
let finish: ((success: boolean) => void) | null = null

function requestLogin(): Promise<boolean> {
  if (!auth.enabled) return Promise.resolve(false)
  if (!waiting) {
    auth.username = null
    auth.dialogOpen = true
    waiting = new Promise<boolean>((resolve) => {
      finish = resolve
    })
  }
  return waiting
}

/** Called by the dialog: after a successful login (true) or when cancelled (false). */
export function closeLoginDialog(success: boolean) {
  auth.dialogOpen = false
  const resolve = finish
  waiting = null
  finish = null
  resolve?.(success)
}

/** Before actions the API client does not see, such as the plain download link (FR-003):
 * make sure there is a session, asking for a login if it expired. */
export async function ensureSession(): Promise<boolean> {
  await loadSession()
  return loggedIn() || requestLogin()
}

onUnauthorized(requestLogin)

/** Only same-app paths are accepted as the target after login (no open redirect). */
export function safeRedirect(value: unknown): string {
  if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//')) return '/'
  if (value.startsWith('/\\') || value.startsWith('/login')) return '/'
  return value
}
