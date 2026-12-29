import { afterEach, expect, test, vi } from 'vitest'
import { diagnose, frames } from './api'

function stream(...chunks: Uint8Array[]) {
  return new ReadableStream<Uint8Array>({
    start(c) { chunks.forEach(chunk => c.enqueue(chunk)); c.close() },
  })
}
const enc = new TextEncoder()
const bytes = enc.encode(': ping\r\n\r\nevent: progress\r\ndata: {"text":\r\ndata: "排队"}\r\n\r\nevent: final\ndata: {"id":2}\n\n')
test('所有字节切点、逐字节和多事件同包均一致', async () => {
  const variants = Array.from(bytes, (_, i) => [bytes.slice(0, i), bytes.slice(i)])
  variants.push(Array.from(bytes, b => Uint8Array.of(b)))
  for (const chunks of variants) {
    const events = []
    for await (const event of frames(stream(...chunks))) events.push(event)
    expect(events).toEqual([{ name: 'progress', payload: { text: '排队' } }, { name: 'final', payload: { id: 2 } }])
  }
})

afterEach(() => vi.unstubAllGlobals())

test.each([
  ['event: progress\ndata: {"requestId":"1"}\n\nevent: final\ndata: {"requestId":"1"}', '提前结束'],
  ['event: error\ndata: {"requestId":"1","message":"上游不可用"}\n\n', '上游不可用'],
  ['event: progress\ndata: {"requestId":"1"}\n\nevent: final\ndata: {"requestId":"2"}\n\n', '编号不一致'],
])('异常流拒绝完成：%s', async (text, reason) => {
  const fetch = vi.fn(async () => new Response(stream(enc.encode(text)), {
    headers: { 'content-type': 'text/event-stream' },
  }))
  vi.stubGlobal('fetch', fetch)
  await expect(diagnose({ caseId: 'R01', question: '排队', windowMinutes: 5 },
    new AbortController().signal, vi.fn())).rejects.toThrow(reason)
  expect(fetch).toHaveBeenCalledTimes(1)
})
