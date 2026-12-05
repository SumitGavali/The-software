import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, asPage, request } from './api'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('asPage', () => {
  it('normalizes an array response without inventing records', () => {
    const records = [{ id: 'rfq-1' }]

    expect(asPage(records)).toEqual({
      items: records,
      total: 1,
      page: 1,
      page_size: 1,
    })
  })

  it('preserves backend pagination metadata', () => {
    expect(asPage({ items: [{ id: 'rfq-1' }], total: 41, page: 3, page_size: 20 })).toEqual({
      items: [{ id: 'rfq-1' }],
      total: 41,
      page: 3,
      page_size: 20,
    })
  })

  it('treats a missing result as an empty page', () => {
    expect(asPage(undefined)).toEqual({ items: [], total: 0, page: 1, page_size: 20 })
  })
})

describe('API errors', () => {
  it('surfaces a conflict instead of treating it as a successful write', async () => {
    vi.stubGlobal('sessionStorage', { getItem: () => null })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ detail: 'The record changed.' }),
      { status: 409, headers: { 'content-type': 'application/json' } },
    )))

    await expect(request('/rfqs/1', { method: 'PATCH' })).rejects.toMatchObject({
      name: 'ApiError',
      status: 409,
      message: 'The record changed.',
    })
  })

  it('rejects unreadable JSON responses', async () => {
    vi.stubGlobal('sessionStorage', { getItem: () => null })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(
      'not json',
      { status: 200, headers: { 'content-type': 'application/json' } },
    )))

    await expect(request('/rfqs')).rejects.toBeInstanceOf(ApiError)
  })
})
