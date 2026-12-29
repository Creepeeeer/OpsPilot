import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig(({ mode }) => {
  const { OPSPILOT_PORT = '8091' } = loadEnv(mode, '.', 'OPSPILOT_PORT')
  if (!/^\d{1,5}$/.test(OPSPILOT_PORT) || +OPSPILOT_PORT < 1 || +OPSPILOT_PORT > 65535)
    throw new Error('无效的本地后端端口')
  return {
    plugins: [vue()],
    server: { host: '127.0.0.1', proxy: { '/api': 'http://127.0.0.1:' + OPSPILOT_PORT } },
  }
})
