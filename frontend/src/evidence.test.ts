import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { expect, test, vi } from 'vitest'
import { capabilities, duration, type Report } from './api'
import Evidence from './Evidence.vue'

test('空状态、未知耗时和真实零值', async () => {
  expect(await renderToString(createSSRApp(Evidence))).toContain('等待采集证据')
  expect(duration(null)).toBe('未知')
  expect(duration(0)).toBe('0 ms')
})

test('工具与摘录仅以文本渲染', async () => {
  const report = {
    observations: [{ id: 'T1', summary: '<script>alert(1)</script>', status: 'TIMEOUT', observedAt: null }],
    citations: [{ id: 'D1', excerpt: '<img src=x onerror=alert(1)>', revision: 2 }],
  } as Report
  const html = await renderToString(createSSRApp(Evidence, { report }))
  expect(html).toContain('&lt;script&gt;')
  expect(html).toContain('&lt;img')
  expect(html).toContain('版本 2')
  expect(html).toContain('未知')
})

test('普通服务不能当作演示实例', async () => {
  vi.stubGlobal('fetch', async () => Response.json({data:{status:'UP'}}))
  try { await expect(capabilities()).rejects.toThrow('未识别') }
  finally { vi.unstubAllGlobals() }
})
