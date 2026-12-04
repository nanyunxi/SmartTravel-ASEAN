/* Service Worker 注册：仅生产环境；离线壳与语言包（随 JS chunk）由 sw.js 缓存 */
export function registerServiceWorker() {
  if (import.meta.env.PROD && 'serviceWorker' in navigator) {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('/sw.js').catch(() => { /* 离线壳注册失败不阻断应用 */ })
    })
  }
}