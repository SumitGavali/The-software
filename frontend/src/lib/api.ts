export type ApiProblem = {
  message: string
  status: number
  detail?: unknown
}

export class ApiError extends Error {
  status: number
  detail?: unknown

  constructor(problem: ApiProblem) {
    super(problem.message)
    this.name = 'ApiError'
    this.status = problem.status
    this.detail = problem.detail
  }
}

const DEFAULT_API_BASE = import.meta.env.PROD
  ? 'https://rfq-intelligence-api.onrender.com/api/v1'
  : '/api/v1'
const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? DEFAULT_API_BASE).replace(/\/$/, '')
const TOKEN_KEY = 'rfq_access_token'

export function getAccessToken() {
  return sessionStorage.getItem(TOKEN_KEY)
}

export function storeAccessToken(token: string | null) {
  if (token) sessionStorage.setItem(TOKEN_KEY, token)
  else sessionStorage.removeItem(TOKEN_KEY)
}

function messageFrom(status: number, body: unknown) {
  const detail = typeof body === 'object' && body !== null && 'detail' in body
    ? (body as { detail: unknown }).detail
    : undefined
  if (typeof detail === 'string') return detail
  if (status === 401) return 'Your session has expired. Sign in again.'
  if (status === 403) return 'You do not have permission to perform this action.'
  if (status === 404) return 'The requested record or operation was not found.'
  if (status === 409) return 'This record changed elsewhere. Refresh it and review before continuing.'
  if (status === 422) return 'Some submitted information is invalid. Check the form and try again.'
  if (status >= 500) return 'The service could not complete the request. Try again later.'
  return `Request failed (${status}).`
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  const token = getAccessToken()
  if (token) headers.set('Authorization', `Bearer ${token}`)
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const response = await fetch(`${API_BASE}${path.startsWith('/') ? path : `/${path}`}`, {
    ...init,
    headers,
    credentials: 'include',
  })
  if (response.status === 204) return undefined as T
  const contentType = response.headers.get('content-type') ?? ''
  let body: unknown
  try {
    body = contentType.includes('application/json') ? await response.json() : await response.text()
  } catch {
    throw new ApiError({ status: response.status, message: 'The service returned an unreadable response.' })
  }
  if (!response.ok) {
    throw new ApiError({
      status: response.status,
      detail: typeof body === 'object' && body !== null && 'detail' in body
        ? (body as { detail: unknown }).detail
        : body,
      message: messageFrom(response.status, body),
    })
  }
  return body as T
}

export const api = {
  get: <T,>(path: string, signal?: AbortSignal) => request<T>(path, { signal }),
  post: <T,>(path: string, body?: unknown, signal?: AbortSignal) => request<T>(path, {
    method: 'POST',
    body: body instanceof FormData ? body : body === undefined ? undefined : JSON.stringify(body),
    signal,
  }),
  patch: <T,>(path: string, body?: unknown) => request<T>(path, {
    method: 'PATCH',
    body: body === undefined ? undefined : JSON.stringify(body),
  }),
  put: <T,>(path: string, body?: unknown) => request<T>(path, {
    method: 'PUT',
    body: body === undefined ? undefined : JSON.stringify(body),
  }),
  delete: (path: string) => request<void>(path, { method: 'DELETE' }),
}

export type PageResult<T> = {
  items: T[]
  total: number
  page: number
  page_size: number
}

export function asPage<T>(response: T[] | Partial<PageResult<T>> | null | undefined): PageResult<T> {
  if (Array.isArray(response)) {
    return { items: response, total: response.length, page: 1, page_size: response.length || 20 }
  }
  const value = response ?? {}
  return {
    items: Array.isArray(value.items) ? value.items : [],
    total: typeof value.total === 'number' ? value.total : value.items?.length ?? 0,
    page: typeof value.page === 'number' ? value.page : 1,
    page_size: typeof value.page_size === 'number' ? value.page_size : 20,
  }
}
