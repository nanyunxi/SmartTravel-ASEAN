import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { RouteLocationNormalizedLoaded } from 'vue-router'

export type TabKey = 'home' | 'destinations' | 'plan' | 'me'
export type NavigationEntry = { fullPath: string; scrollY: number }

const STORAGE_KEY = 'zhiyou.v1.tabBackStacks'
export const TAB_ROOTS: Record<TabKey, string> = {
  home: '/',
  destinations: '/destinations',
  plan: '/trips',
  me: '/me'
}

export function tabForPath(path: string): TabKey {
  if (path.startsWith('/destinations')) return 'destinations'
  if (path.startsWith('/itinerary') || path.startsWith('/share') || path.startsWith('/offline') || path.startsWith('/trips')) return 'plan'
  if (path.startsWith('/me')) return 'me'
  return 'home'
}

function emptyStacks(): Record<TabKey, NavigationEntry[]> {
  return { home: [], destinations: [], plan: [], me: [] }
}

function loadStacks(): Record<TabKey, NavigationEntry[]> {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)
    if (!raw) return emptyStacks()
    const parsed = JSON.parse(raw) as Partial<Record<TabKey, NavigationEntry[]>>
    return {
      home: Array.isArray(parsed.home) ? parsed.home.slice(-20) : [],
      destinations: Array.isArray(parsed.destinations) ? parsed.destinations.slice(-20) : [],
      plan: Array.isArray(parsed.plan) ? parsed.plan.slice(-20) : [],
      me: Array.isArray(parsed.me) ? parsed.me.slice(-20) : []
    }
  } catch {
    return emptyStacks()
  }
}

function routeChain(route: RouteLocationNormalizedLoaded) {
  const tab = tabForPath(route.path)
  const root = TAB_ROOTS[tab]
  if (route.name === 'destination-scenic') {
    const city = String(route.params.city ?? '')
    const district = String(route.params.district ?? '')
    return [root, `/destinations/${city}`, `/destinations/${city}/${district}`, route.fullPath]
  }
  if (route.name === 'destination-district') {
    const city = String(route.params.city ?? '')
    return [root, `/destinations/${city}`, route.fullPath]
  }
  if (route.name === 'destination-city') return [root, route.fullPath]
  if (route.fullPath === root) return [root]
  return [root, route.fullPath]
}

export const useNavigationStore = defineStore('navigation', () => {
  const stacks = ref<Record<TabKey, NavigationEntry[]>>(loadStacks())

  function persist() {
    try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify(stacks.value)) } catch { /* 内存态仍可用 */ }
  }

  /* 按 routeChain 重建栈时，保留已有条目的滚动位置。
     原实现一律写 scrollY: 0：每次从城市页下钻到区县/景点，`!from?.name`
     或 `!current.length` 分支会重建整条链，把之前 saveScroll 记下的父级
     位置抹成 0——用户返回上级时跳回顶部，这就是「返回栈偶尔不对」的另一根因。 */
  function chainEntries(route: RouteLocationNormalizedLoaded, current: NavigationEntry[]): NavigationEntry[] {
    return routeChain(route).map(fullPath => {
      const existing = current.find(item => item.fullPath === fullPath)
      return existing ?? { fullPath, scrollY: 0 }
    })
  }

  function record(route: RouteLocationNormalizedLoaded, from?: RouteLocationNormalizedLoaded) {
    // 登录 / 注册 / 后台这类无标签栏的路由不属于任何标签页，不记入标签返回栈；
    // 否则登录成功（replace 回原页）后，点「首页」会被 lastPath 带回登录页
    if (!route.meta.tab) return
    const tab = tabForPath(route.path)
    const entry: NavigationEntry = { fullPath: route.fullPath, scrollY: 0 }
    const current = stacks.value[tab]
    const existingIndex = current.findIndex(item => item.fullPath === route.fullPath)
    if (!from?.name) {
      stacks.value[tab] = chainEntries(route, current)
    } else if (existingIndex >= 0) {
      stacks.value[tab] = current.slice(0, existingIndex + 1)
    } else if (route.fullPath === TAB_ROOTS[tab]) {
      stacks.value[tab] = [{ ...entry, scrollY: current.find(x => x.fullPath === route.fullPath)?.scrollY ?? 0 }]
    } else if (!current.length) {
      stacks.value[tab] = chainEntries(route, current)
    } else {
      stacks.value[tab] = [...current, entry].slice(-20)
    }
    persist()
  }

  function lastPath(tab: TabKey) {
    return stacks.value[tab].at(-1)?.fullPath ?? TAB_ROOTS[tab]
  }

  function saveScroll(fullPath: string, scrollY: number) {
    for (const tab of Object.keys(stacks.value) as TabKey[]) {
      const entry = stacks.value[tab].find(item => item.fullPath === fullPath)
      if (entry) entry.scrollY = scrollY
    }
    persist()
  }

  function scrollFor(fullPath: string) {
    for (const tab of Object.keys(stacks.value) as TabKey[]) {
      const entry = stacks.value[tab].find(item => item.fullPath === fullPath)
      if (entry) return entry.scrollY
    }
    return 0
  }

  function rebuild(route: RouteLocationNormalizedLoaded) {
    const tab = tabForPath(route.path)
    stacks.value[tab] = chainEntries(route, stacks.value[tab]).slice(-20)
    persist()
  }

  return { stacks, record, rebuild, lastPath, saveScroll, scrollFor }
})
