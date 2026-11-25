import { createRouter, createWebHistory } from 'vue-router'
import { getSession } from '@/api/client'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'home', component: () => import('@/views/HomeView.vue') },
    { path: '/login', name: 'login', component: () => import('@/views/LoginView.vue') },
    { path: '/chat/:id', name: 'chat', component: () => import('@/views/ChatView.vue') },
    { path: '/trips', name: 'trips', component: () => import('@/views/TripsView.vue') },
    { path: '/itinerary/:id', name: 'itinerary', component: () => import('@/views/ItineraryView.vue') },
    { path: '/itinerary/:id/local-card', name: 'local-card', component: () => import('@/views/LocalCardView.vue') },
    { path: '/share/:token', name: 'share', component: () => import('@/views/ShareView.vue') },
    { path: '/offline/:id?', name: 'offline', component: () => import('@/views/OfflineView.vue') },
    { path: '/me', name: 'me', component: () => import('@/views/MeView.vue') },
    {
      path: '/admin',
      component: () => import('@/views/admin/AdminLayout.vue'),
      children: [
        { path: '', redirect: '/admin/facts' },
        { path: 'facts', name: 'admin-facts', component: () => import('@/views/admin/AdminFactsView.vue') },
        { path: 'imports', name: 'admin-imports', component: () => import('@/views/admin/AdminImportsView.vue') },
        { path: 'feedback', name: 'admin-feedback', component: () => import('@/views/admin/AdminFeedbackView.vue') },
        { path: 'eval', name: 'admin-eval', component: () => import('@/views/admin/AdminEvalView.vue') }
      ]
    },
    { path: '/:pathMatch(.*)*', redirect: '/' }
  ],
  scrollBehavior() {
    return { top: 0 }
  }
})

router.beforeEach((to) => {
  if (to.path.startsWith('/admin')) {
    const s = getSession()
    if (!s || s.user.role !== 'admin') {
      return { path: '/login', query: { next: to.fullPath } }
    }
  }
  return true
})

export default router