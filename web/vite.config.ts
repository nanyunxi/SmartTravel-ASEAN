import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

const root = fileURLToPath(new URL('.', import.meta.url))

export default defineConfig(({ mode }) => {
  /* 真实后端联调：VITE_API_PROXY 指向后端源（如 http://127.0.0.1:8000）时，把 /api 同源转发过去。
     后端没有开 CORS，浏览器从开发服务器跨源直连会被拦；SSE 也按流式透传。不设置则与原先完全一致。 */
  const proxyTarget = loadEnv(mode, root, 'VITE_').VITE_API_PROXY
  return {
    plugins: [vue()],
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url))
      }
    },
    server: {
      port: 5173,
      host: '127.0.0.1',
      proxy: proxyTarget ? { '/api': { target: proxyTarget, changeOrigin: true } } : undefined
    },
    build: {
      target: 'es2020',
      chunkSizeWarningLimit: 1600
    }
  }
})
