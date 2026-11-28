// FR-017 to FR-019: session state shared by the whole app, login and logout, and the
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
  if (state.username) auth.lastUsername = state.username
  auth.loaded = true
}

/** Log in; throws an ApiError with the backend's message, or if no cookie was stored. */
export async function login(username: string, password: string): Promise<void> {
  await authApi.login(username, password)
  await loadSession()
  if (auth.username === null) throw new ApiError(0, COOKIE_NOT_STORED)
}

export async function logout(): Promise<void> {
  await authApi.logout()
  auth.username = null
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
