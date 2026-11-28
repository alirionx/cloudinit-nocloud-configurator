// Thin wrapper around the REST API (FR-004, FR-015, FR-017, FR-018).
import type {
  AppUser,
  LogoutResponse,
  Configuration,
  Defaults,
  ConfigurationSummary,
  FileName,
  Issue,
  ParseResponse,
  PreviewResponse,
  YamlError,
  SessionState,
  StoredConfiguration,
} from './types'

/** An API error. `issues` holds field-level validation errors (HTTP 422). */
export class ApiError extends Error {
  readonly status: number
  readonly issues: Issue[]
  /** YAML errors with line numbers (parse endpoint, FR-014). */
  readonly yamlErrors: YamlError[]

  constructor(status: number, message: string, issues: Issue[] = [], yamlErrors: YamlError[] = []) {
    super(message)
    this.status = status
    this.issues = issues
    this.yamlErrors = yamlErrors
  }
}

interface ValidationDetail {
  loc: (string | number)[]
  msg: string
  type?: string
  line?: number | null
}

/**
 * FR-017: called when a request is answered with 401 (session expired). Resolves to true
 * once the user has logged in again; the request is then repeated once, so unsaved
 * changes are not lost. Registered by the auth composable.
 */
let unauthorizedHandler: (() => Promise<boolean>) | null = null

export function onUnauthorized(handler: (() => Promise<boolean>) | null) {
  unauthorizedHandler = handler
}

async function request<T>(
  method: string,
  url: string,
  body?: unknown,
  signal?: AbortSignal,
  retry = true,
): Promise<T> {
  const response = await fetch(url, {
    method,
    signal,
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  // The auth endpoints answer 401 for wrong credentials, not for an expired session.
  if (response.status === 401 && retry && unauthorizedHandler && !url.startsWith(AUTH)) {
    if (await unauthorizedHandler()) return request<T>(method, url, body, signal, false)
  }
  if (response.status === 204) return undefined as T
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = data?.detail
    if (response.status === 422 && Array.isArray(detail) && detail.some((d: ValidationDetail) => d.type === 'yaml_error')) {
      const errors = (detail as ValidationDetail[]).map((d) => ({ line: d.line ?? null, msg: d.msg }))
      throw new ApiError(422, 'The YAML contains errors.', [], errors)
    }
    if (response.status === 422 && Array.isArray(detail)) {
      // Drop the leading "body" segment so paths match the form model.
      const issues = (detail as ValidationDetail[]).map((d) => ({
        loc: d.loc[0] === 'body' ? d.loc.slice(1) : d.loc,
        msg: d.msg,
      }))
      throw new ApiError(422, 'Please correct the highlighted fields.', issues)
    }
    throw new ApiError(response.status, typeof detail === 'string' ? detail : response.statusText)
  }
  return data as T
}

const BASE = '/api/configurations'
const AUTH = '/api/auth/'
const USERS = '/api/users'

export const api = {
  list: () => request<ConfigurationSummary[]>('GET', BASE),
  get: (id: string) => request<StoredConfiguration>('GET', `${BASE}/${id}`),
  create: (config: Configuration) => request<StoredConfiguration>('POST', BASE, config),
  update: (id: string, config: Configuration, revision: string) =>
    request<StoredConfiguration>('PUT', `${BASE}/${id}`, { ...config, revision }),
  remove: (id: string) => request<void>('DELETE', `${BASE}/${id}`),
  duplicate: (id: string) => request<StoredConfiguration>('POST', `${BASE}/${id}/duplicate`),
  preview: (config: Configuration, signal?: AbortSignal) =>
    request<PreviewResponse>('POST', '/api/preview', config, signal),
  parse: (configuration: Configuration, file: FileName, content: string) =>
    request<ParseResponse>('POST', '/api/parse', { configuration, file, content }),
  defaults: () => request<Defaults>('GET', '/api/defaults'),
  imageUrl: (id: string, format: ImageFormat) => `${BASE}/${id}/image?format=${format}`,
}

/** FR-017: login, logout and session state. */
export const authApi = {
  session: () => request<SessionState>('GET', `${AUTH}session`),
  login: (username: string, password: string) =>
    request<void>('POST', `${AUTH}login`, { username, password }),
  logout: () => request<LogoutResponse>('POST', `${AUTH}logout`),
  /** FR-020: start the sign-in at the OpenID Connect provider (a page navigation). */
  oidcLoginUrl: (redirect: string) => `${AUTH}oidc/login?redirect=${encodeURIComponent(redirect)}`,
}

/** FR-018: user management. */
export const usersApi = {
  list: () => request<AppUser[]>('GET', USERS),
  create: (username: string, password: string) =>
    request<AppUser>('POST', USERS, { username, password }),
  setPassword: (username: string, password: string) =>
    request<void>('PUT', `${USERS}/${encodeURIComponent(username)}/password`, { password }),
  remove: (username: string) => request<void>('DELETE', `${USERS}/${encodeURIComponent(username)}`),
}

export type ImageFormat = 'iso' | 'raw' | 'qcow2'
