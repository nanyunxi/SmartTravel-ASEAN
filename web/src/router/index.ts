import { createRouter, createWebHistory } from 'vue-router'
import { getSession } from '@/api/client'
import { useNavigationStore } from '@/stores/navigation'
import { hasSeenWelcome } from '@/utils/firstVisit'
import { safeNext } from '@/utils/safeNext'

/* 鉴权页：首访引导 / 登录 / 注册。三者共用同一套「已登录跳走」与 next 白名单规则 */
const AUTH_PATHS = ['/welcome', '/login', '/register']

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'home', component: () => import('@/views/HomeView.vue'), meta: { tab: 'home' } },
    { path: '/destinations', name: 'destinations', component: () => import('@/views/DestinationsView.vue'), meta: { tab: 'destinations', level: 'root' } },
    { path: '/destinations/:city', name: 'destination-city', component: () => import('@/views/AttractionGalleryView.vue'), meta: { tab: 'destinations', level: 'city' } },
    { path: '/destinations/:city/:district', name: 'destination-district', component: () => import('@/views/AttractionGalleryView.vue'), meta: { tab: 'destinations', level: 'district' } },
    { path: '/destinations/:city/:district/:scenicId', name: 'destination-scenic', component: () => import('@/views/ScenicDetailView.vue'), meta: { tab: 'destinations', level: 'scenic' } },
    { path: '/news', name: 'news', component: () => import('@/views/NewsView.vue'), meta: { tab: 'home' } },
    { path: '/login', name: 'login', component: () => import('@/views/LoginView.vue') },
    { path: '/register', name: 'register', component: () => import('@/views/RegisterView.vue') },
    // 首次进入的登录引导页（移动端）：可登录、可注册、可跳过以游客身份进入
    { path: '/welcome', name: 'welcome', component: () => import('@/views/WelcomeView.vue') },
    // 聊天页没有标签栏，但沿用旧行为：记入 home 标签的返回栈，点「首页」可回到上次对话
    { path: '/chat/:id', name: 'chat', component: () => import('@/views/ChatView.vue'), meta: { tab: 'home' } },
    { path: '/trips', name: 'trips', component: () => import('@/views/TripsView.vue'), meta: { tab: 'plan' } },
    { path: '/itinerary/:id', name: 'itinerary', component: () => import('@/views/ItineraryView.vue'), meta: { tab: 'plan' } },
    { path: '/itinerary/:id/local-card', name: 'local-card', component: () => import('@/views/LocalCardView.vue'), meta: { tab: 'plan' } },
    { path: '/share/:token', name: 'share', component: () => import('@/views/ShareView.vue'), meta: { tab: 'plan' } },
    { path: '/offline/:id?', name: 'offline', component: () => import('@/views/OfflineView.vue'), meta: { tab: 'plan' } },
    { path: '/me', name: 'me', component: () => import('@/views/MeView.vue'), meta: { tab: 'me' } },
    { path: '/me/feedback', name: 'me-feedback', component: () => import('@/views/MeFeedbackView.vue'), meta: { tab: 'me' } },
    // 紧急与服务信息页：信息层只读，无 meta.tab → 不入标签返回栈、无 tabbar，顶栏返回
    { path: '/services', name: 'services', component: () => import('@/views/ServicesView.vue') },
    {
      path: '/admin',
      component: () => import('@/views/admin/AdminLayout.vue'),
      children: [
        { path: '', redirect: '/admin/imports' },
        { path: 'facts', name: 'admin-facts', component: () => import('@/views/admin/AdminFactsView.vue') },
        { path: 'imports', name: 'admin-imports', component: () => import('@/views/admin/AdminImportsView.vue') },
        { path: 'eval', name: 'admin-eval', component: () => import('@/views/admin/AdminEvalView.vue') },
        { path: 'feedback', redirect: '/admin/facts' }
      ]
    },
    { path: '/:pathMatch(.*)*', redirect: '/' }
  ],
  scrollBehavior(to, _from, savedPosition) {
    if (savedPosition) return savedPosition
    const scrollY = useNavigationStore().scrollFor(to.fullPath)
    return scrollY > 0 ? { top: scrollY } : { top: 0 }
  }
})

export const CHAT_RETURN_KEY = 'zhiyou.v1.chat.returnTo'

router.beforeEach((to, from) => {
  if (from.fullPath) useNavigationStore().saveScroll(from.fullPath, window.scrollY)

  /* 每次从非 chat 路由新进入对话都更新来源；只有「报告页看完回来」是伪进入，不覆盖。
     旧逻辑用「KEY 已存在就不写」防死循环，代价是来源永远停在第一次进入对话的页面：
     从 /trips 进过一次后，之后每次从首页进对话，返回都会被送回 /trips
     ——这正是「返回栈偶尔不对」的根因之一。防死循环只需排除报告页即可。 */
  if (to.path.startsWith('/chat/') && !from.path.startsWith('/chat/') && from.fullPath
      && !from.path.startsWith('/itinerary/')) {
    sessionStorage.setItem(CHAT_RETURN_KEY, from.fullPath)
  }

  // admin 后台：仅管理员可进
  if (to.path.startsWith('/admin')) {
    const s = getSession()
    if (!s || s.user.role !== 'admin') {
      return { path: '/login', query: { next: to.fullPath } }
    }
    return true
  }

  /* 首次进入引导：新用户第一次打开站点先到登录页。
     - 已登录 / 已走过欢迎流程（含点「先逛逛」）/ 正在登录注册流程内 → 一律放行；
     - 仅拦首页级入口，深链（分享、离线、行程）保留直达，避免破坏分享与回访。 */
  const inAuthFlow = AUTH_PATHS.includes(to.path)
  const deepLink = /^\/(share|offline|itinerary|destinations)/.test(to.path)
  if (!inAuthFlow && !deepLink && !getSession() && !hasSeenWelcome()) {
    return { path: '/welcome', query: { next: to.fullPath } }
  }
  /* 已登录用户不该再看到欢迎 / 登录 / 注册页：直接送去目标页（或首页）。
     否则登录成功后若被任何路径带回 /welcome，会停在登录表单上，看起来像"没登录成功"；
     已登录还能进 /register 则会再建一个账号。
     next 一律过 safeNext：只接受站内路径，鉴权页自指（防死循环）与外站一律落首页。 */
  if (AUTH_PATHS.includes(to.path) && getSession()) {
    return safeNext(to.query.next)
  }
  return true
})

router.afterEach((to, from) => {
  useNavigationStore().record(to, from)
})

export default router
