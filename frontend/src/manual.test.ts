import { expect, test, vi } from 'vitest'
import { searchManual } from './api'

test('手册使用独立请求，支持无匹配和服务错误', async () => {
  const data = { terms: ['xyz'], results: [] }
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ code: 'OK', data }))
    .mockResolvedValueOnce(Response.json({}, { status: 503 }))
  vi.stubGlobal('fetch', fetch)
  const signal = new AbortController().signal
  try {
    expect(await searchManual('xyz', signal)).toEqual(data)
    expect(fetch).toHaveBeenCalledWith('/api/demo/retrieval', expect.objectContaining({
      signal, body: JSON.stringify({ query:'xyz', topK:6 }),
    }))
    await expect(searchManual('xyz', signal)).rejects.toThrow('检索失败')
  } finally { vi.unstubAllGlobals() }
})
