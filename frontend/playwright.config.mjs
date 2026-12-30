import { defineConfig } from '@playwright/test'
import { createServer } from 'node:net'

const host = '127.0.0.1'
async function freePort() {
  const server = createServer()
  await new Promise((resolve, reject) => server.once('error', reject).listen(0, host, resolve))
  const port = server.address().port
  await new Promise(resolve => server.close(resolve))
  return port
}

// Playwright 的 worker 会再次加载配置，必须沿用主进程选定的两个端口。
if (!process.env.TEST_WORKER_INDEX) {
  process.env.OPSPILOT_TEST_API = String(await freePort())
  do {
    process.env.OPSPILOT_TEST_UI = String(await freePort())
  } while (process.env.OPSPILOT_TEST_UI === process.env.OPSPILOT_TEST_API)
}
const { OPSPILOT_TEST_API: api, OPSPILOT_TEST_UI: ui } = process.env
const sameOrigin = process.env.OPSPILOT_TEST_SAME_ORIGIN === '1'
const baseURL = `http://${host}:${sameOrigin ? api : ui}`

export default defineConfig({
  testDir: 'e2e',
  workers: 1,
  reporter: 'list',
  use: {
    baseURL,
    channel: process.env.PW_CHANNEL || (process.platform === 'win32' ? 'msedge' : undefined),
    screenshot: 'only-on-failure',
  },
  webServer: [
    { command: `uv run --directory ../backend python -m evals.demo --port ${api} ${sameOrigin ? '--ui' : ''}`,
      url: `http://${host}:${api}/api/demo`, reuseExistingServer: false },
    ...sameOrigin ? [] : [{ command: `node node_modules/vite/bin/vite.js --port ${ui} --strictPort`,
      env: { OPSPILOT_PORT: String(api) }, url: baseURL, reuseExistingServer: false }],
  ],
})
