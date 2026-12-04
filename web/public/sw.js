/* 智游东盟离线壳：预缓存应用壳 + 语言包（语言包随 JS chunk 一并缓存）+ stale-while-revalidate */
const CACHE = 'zhiyou-shell-v2'
const SHELL = ['/', '/index.html', '/favicon.svg']

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()))
})

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim())
  )
})

self.addEventListener('fetch', (e) => {
  const req = e.request
  if (req.method !== 'GET') return
  const url = new URL(req.url)
  if (url.origin !== location.origin) return

  if (req.mode === 'navigate') {
    e.respondWith(
      fetch(req).then((res) => {
        const copy = res.clone()
        caches.open(CACHE).then((c) => c.put('/index.html', copy))
        return res
      }).catch(() => caches.match('/index.html'))
    )
    return
  }

  /* 静态资源（含承载四语语言包的 JS chunk）：缓存优先 + 后台更新 */
  e.respondWith(
    caches.match(req).then((cached) => {
      const fetching = fetch(req).then((res) => {
        if (res.ok) {
          const copy = res.clone()
          caches.open(CACHE).then((c) => c.put(req, copy))
        }
        return res
      }).catch(() => cached)
      return cached || fetching
    })
  )
})