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

  /* 记录进入 AI 对话的来源页：从非 chat 路由进 /chat/:id 时记下来源，
     供 ChatView 返回按钮「从哪来回哪去」。在 chat 内部切换会话不覆盖；
     深链直接进 chat 时 from 为空，回退默认首页。
     两个防死循环条件（实测：报告页点返回 → browser back 回对话 → 这里把
     KEY 覆盖成报告页 → 对话页「返回」又进报告 → 报告 back 又回对话，无限环）：
     - KEY 已存在时不覆盖（保留最初进入对话的来源）；
     - 从报告页（/itinerary/:id）回到对话不覆盖——那是「看完报告回来」，
       不是一次新的进入。 */
  if (to.path.startsWith('/chat/') && !from.path.startsWith('/chat/') && from.fullPath
      && !sessionStorage.getItem(CHAT_RETURN_KEY)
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