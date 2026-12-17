<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { USE_HTTP, api, errCode } from '@/api/client'
import type { Itinerary } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { usePlanStore } from '@/stores/plan'
import { useUiStore } from '@/stores/ui'
import KarstScene from '@/components/KarstScene.vue'
import AseanBand from '@/components/AseanBand.vue'
import TrustBadge from '@/components/TrustBadge.vue'
import ItineraryDays from '@/components/itinerary/ItineraryDays.vue'
import LangSwitch from '@/components/LangSwitch.vue'
import ContentLocaleNotice from '@/components/ContentLocaleNotice.vue'
import Icon from '@/components/Icon.vue'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const plan = usePlanStore()
const ui = useUiStore()
const it = ref<Itinerary | null>(null)
const loading = ref(true)
const error = ref<string | null>(null)
const cloning = ref(false)

/* GET /share/{token}：公开只读。mock 同步返回，不经过加载态（与原先一致）；真实后端要等网络 */
function load(): Promise<void> {
  error.value = null
  let pending: Itinerary | Promise<Itinerary>
  try {
    pending = api.getByShareToken(route.params.token as string)
  } catch (e) {
    // 同步抛出（mock 的链接失效）：与异步失败同样处理，不静默吞错、不崩 mounted
    error.value = errCode(e) ?? 'INTERNAL'
    loading.value = false
    ui.handleApiError(e)
    return Promise.resolve()
  }
  if (!(pending instanceof Promise)) {
    it.value = pending
    loading.value = false
    return Promise.resolve()
  }
  loading.value = true
  return pending
    .then(v => { it.value = v })
    .catch(e => {
      error.value = errCode(e) ?? 'INTERNAL'
      // 链接失效 / 后端不可达：除错误态外按 code 提示，不静默吞错
      ui.handleApiError(e)
    })
    .finally(() => { loading.value = false })
}
onMounted(() => {
  const loaded = load()
  /* 供底部胶囊的「保存离线」使用 */
  void plan.loadByToken(route.params.token as string)
  /* 登录回跳（/login?next=/share/:token?clone=1）：已登录则自动完成克隆；真实后端要等行程加载完 */
  void loaded.then(maybeCloneAfterLogin)
})

/* 「存为我的行程」：游客先去登录（带 next 回跳），回来后自动克隆并进入新行程 */
function cloneMine() {
  if (!auth.isLoggedIn) {
    router.push({ path: '/login', query: { next: `/share/${route.params.token}?clone=1` } })
    return
  }
  void doClone()
}
function maybeCloneAfterLogin() {
  if (route.query.clone === '1' && auth.isLoggedIn && it.value) void doClone()
}
async function doClone() {
  if (cloning.value) return
  cloning.value = true
  try {
    // 真实后端没有「按分享令牌复制行程」的接口：api 层抛 UNSUPPORTED_BY_SERVER，在这里按 code 提示
    const clone = await api.cloneItineraryByToken(route.params.token as string)
    ui.toastKey('share.cloned', 'success')
    router.replace(`/itinerary/${clone.id}`)
  } catch (e) {
    ui.handleApiError(e)
  } finally { cloning.value = false }
}

async function share() {
  const url = `${location.origin}/share/${route.params.token}`
  try {
    await navigator.clipboard.writeText(url)
    ui.toastKey('itinerary.shareCopied', 'success')
  } catch {
    window.prompt('Copy link', url)
  }
}
</script>

<template>
  <div class="sharepage">
    <div v-if="loading" class="share__state">
      <div class="skeleton" style="width: 220px; height: 24px" />
      <div class="skeleton" style="width: 100%; max-width: 480px; height: 160px; margin-top: 16px" />
    </div>
    <div v-else-if="error || !it" class="share__state share__state--error">
      <Icon name="warn" :size="30" />
      <p>{{ $t('itinerary.noItinerary') }}</p>
      <div class="share__stateacts">
        <button class="btn btn--ghost btn--sm" @click="load">{{ $t('common.retry') }}</button>
        <button class="btn btn--ghost btn--sm" @click="router.push('/')">{{ $t('common.back') }}</button>
      </div>
    </div>
    <div v-else class="share">
      <AseanBand />
      <header class="share__hero">
        <div class="share__herotext">
          <div class="share__brand"><span class="seal">智游</span><b>{{ $t('app.name') }}</b></div>
          <h1>{{ it.title }}</h1>
          <div class="share__meta">
            <TrustBadge :status="it.status" />
            <span class="tag tag--ghost">{{ $t('share.readonly') }} · v{{ it.version }}</span>
          </div>
        </div>
        <KarstScene band class="share__scene" />
      </header>
      <div class="share__body">
        <!-- 泰语界面：分享的行程内容回退 en，顶部持久提示 -->
        <ContentLocaleNotice />
        <div class="share__noterow">
          <LangSwitch compact />
          <span class="share__note">{{ $t('share.snapshotNote') }}</span>
        </div>
        <!-- 与可编辑行程页共用同一套「一天一块 / 一景点一卡」结构（只读） -->
        <ItineraryDays class="share__days" :days="it.plan_json.days" />
        <router-link class="share__svclink" :to="{ path: '/services', query: { from: route.fullPath } }">
          <Icon name="flag" :size="12" /> {{ $t('services.footerLink') }}
        </router-link>
        <p class="demo-note">{{ $t(USE_HTTP ? 'app.liveNote' : 'app.demoNote') }}</p>
      </div>

      <!-- 底部悬浮胶囊操作栏（与 TabBar 同款材质）：保存离线 / 分享 / 开始规划 -->
      <div class="share__actions float-capsule">
        <button class="share__act" @click="plan.saveOffline()">
          <Icon name="offline" :size="22" /><span>{{ $t('itinerary.offlineSave') }}</span>
        </button>
        <button class="share__act" @click="share">
          <Icon name="share" :size="22" /><span>{{ $t('itinerary.share') }}</span>
        </button>
        <!-- 「我也要做一份」：已登录直接克隆快照为自己的行程；未登录先登录（带 next 回跳自动完成） -->
        <button class="share__act share__act--primary" :disabled="cloning" @click="cloneMine">
          <Icon name="spark" :size="22" /><span>{{ $t('share.openApp') }}</span>
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.sharepage { min-height: 100vh; background: var(--paper); }
.share__hero { position: relative; overflow: hidden; background: var(--paper); }
.share__scene { display: block; width: 100%; height: 120px; }
.share__herotext { position: relative; z-index: 2; padding: 16px 20px 14px; color: var(--ink-900); display: flex; flex-direction: column; }
.share__brand { display: flex; align-items: center; gap: 9px; }
.share__brand b { font-family: var(--font-display); font-size: 16px; font-weight: 800; }
.share__herotext h1 { font-size: 23px; font-weight: 800; margin-top: 12px; }
.share__meta { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
.share__body { max-width: var(--app-max); margin: 0 auto; padding: 14px 14px calc(var(--tabbar-h) + env(safe-area-inset-bottom)); }
.share__noterow { display: flex; flex-direction: column; align-items: flex-start; gap: 8px; margin-bottom: 14px; }
.share__note { font-size: 12px; color: var(--text-3); line-height: 1.5; }
.share__days { display: flex; flex-direction: column; gap: 12px; margin-bottom: 18px; }
.share__svclink { display: inline-flex; align-items: center; gap: 5px; margin-bottom: 14px; min-height: 40px; padding: 0 12px; border: 1px solid var(--line); border-radius: 999px; background: var(--surface); color: var(--text-2); font-size: 12px; font-weight: 700; text-decoration: none; }
.share__svclink:hover { color: var(--jade-700); border-color: var(--jade-300); }
/* 底部胶囊操作栏：形状与材质来自全局 .float-capsule */
.share__actions { gap: 4px; }
.share__act {
  flex: 1; min-width: 48px; min-height: 48px;
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px;
  border: none; background: none; cursor: pointer;
  color: var(--text-2); font-size: 11px; font-weight: 700; line-height: 1.2;
  padding: 2px 4px; border-radius: 32px;
  white-space: nowrap;
  transition: all var(--dur-fast);
}
.share__act span { max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
.share__act--primary { color: var(--mini-primary-deep); }
.share__act:hover { background: var(--jade-050); color: var(--jade-700); }
.share__act--primary:hover { background: var(--mini-primary-soft); color: var(--mini-primary-deep); }
.share__act:disabled { opacity: 0.6; }
.share__state { display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 80px 20px; color: var(--text-3); }
.share__state > svg { color: var(--cinnabar); }
.share__state--error { min-height: 72vh; justify-content: center; padding-bottom: 120px; }
.share__stateacts { display: flex; gap: 8px; }
</style>