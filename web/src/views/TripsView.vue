<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { USE_HTTP, api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import type { Itinerary } from '@/api/types'
import { deleteSnapshot, listSnapshots, type Snapshot } from '@/sw/snapshot'
import { useUiStore } from '@/stores/ui'
import TrustBadge from '@/components/TrustBadge.vue'
import Icon from '@/components/Icon.vue'

const router = useRouter()
const { tm, t } = useI18n()
const ui = useUiStore()
const auth = useAuthStore()
const trips = ref<Itinerary[]>([])
const snaps = ref<Snapshot[]>([])
const loading = ref(true)
const error = ref(false)
const deletingId = ref<number | null>(null)

onMounted(async () => {
  loading.value = true
  error.value = false
  try {
    // 真实后端：GET /itineraries 重新拉取后再读镜像；mock 下是空操作
    await api.refreshItineraries()
  } catch (e) {
    // 拉取失败不挡住整页：保留镜像里已有的行程，原因交给错误码中枢提示
    if (USE_HTTP) ui.handleApiError(e)
  }
  try {
    trips.value = api.listMyItineraries()
    snaps.value = await listSnapshots()
  } catch {
    error.value = true
  } finally {
    loading.value = false
  }
})

/* 两个生成按钮统一进 AI 对话页（与首页 goChat 约定一致）：
   - 开始规划：空输入进对话页，由 ChatView 显示引导；
   - 免登录试生成：预置「两天一晚」并先补游客令牌，避免首条消息 GUEST_INVALID 回滚。 */
async function goChat(payload: string) {
  if (!auth.isLoggedIn && !api.hasGuestToken()) {
    await api.guestSession().catch(() => { /* 失败交由发送链路统一提示 */ })
  }
  if (payload) sessionStorage.setItem('zhiyou.pendingInput', JSON.stringify({ text: payload, rhythm: 'relaxed' }))
  await router.push('/chat/new')
}

/* 删除已有行程：先确认（不可恢复），再调 DELETE 接口；同时清掉本机离线快照。
   列表里即时移除该行，避免整页重拉闪烁；失败交由错误码中枢提示。 */
async function removeTrip(it: Itinerary) {
  if (deletingId.value != null) return
  const ok = await ui.confirm('', t('itinerary.confirmDeleteTrip', { title: it.title ?? '' }))
  if (!ok) return
  deletingId.value = it.id
  try {
    await api.deleteItinerary(it.id)
    await deleteSnapshot(it.id)
    trips.value = trips.value.filter(x => x.id !== it.id)
    snaps.value = snaps.value.filter(s => s.itinerary.id !== it.id)
    ui.toastKey('itinerary.deletedTrip', 'success')
  } catch (e) {
    ui.handleApiError(e)
  } finally {
    deletingId.value = null
  }
}
</script>

<template>
  <div class="trips">
    <header class="topbar">
      <div class="topbar__title">{{ $t('nav.plan') }}</div>
      <button class="btn btn--primary btn--sm trips__start" @click="goChat('')"><Icon name="plus" :size="14" /> {{ $t('home.startCta') }}</button>
    </header>
    <div class="trips__body">
      <div v-if="loading" class="trips__empty">
        <div class="skeleton" style="width: 200px; height: 20px" />
        <div class="skeleton" style="width: 260px; height: 64px; margin-top: 10px" />
      </div>
      <div v-else-if="error" class="trips__empty">
        <Icon name="warn" :size="28" />
        <p>{{ $t('errors.generic') }}</p>
      </div>
      <template v-else>
      <div class="section-head"><span class="section-head__zh">{{ $t('home.recent') }}</span></div>
      <div v-if="trips.length" class="trips__list" :class="{ 'anim-stagger': trips.length <= 50 }">
        <!-- 示例行程也进可编辑的行程页，才能看到出发地与卡片「⋯」；分享链接 /share/:token 仍是只读快照 -->
        <div v-for="it in trips" :key="it.id" class="trips__row">
          <button class="trips__item card card--hover" @click="router.push(`/itinerary/${it.id}`)">
            <div class="trips__main">
              <b>{{ it.title }}</b>
              <span class="num">{{ it.created_at.slice(0, 10) }} · v{{ it.version }} · {{ it.plan_json.days.length }} {{ $t('common.day') }}</span>
            </div>
            <div class="trips__side">
              <TrustBadge :status="it.status" />
              <Icon name="chevron" :size="15" />
            </div>
          </button>
          <!-- 示例行程不是用户创建的，不给删除入口 -->
          <button
            v-if="it.share_token !== 'demo-sample'"
            type="button"
            class="trips__del"
            :aria-label="$t('itinerary.deleteTrip')"
            :title="$t('itinerary.deleteTrip')"
            :disabled="deletingId === it.id"
            @click.stop="removeTrip(it)"
          >
            <Icon name="trash" :size="16" />
          </button>
        </div>
      </div>
      <div v-else class="trips__empty">
        <p>{{ $t('home.noRecent') }}</p>
        <button class="btn btn--primary trips__anon" @click="goChat((tm('chat.examples') as string[])[0] ?? '')">{{ $t('home.tryAnon') }}</button>
      </div>

      <div class="section-head"><span class="section-head__zh">{{ $t('offline.title') }}</span></div>
      <div v-if="snaps.length" class="trips__snaps">
        <button v-for="s in snaps" :key="s.id" class="trips__snap" @click="router.push(`/offline/${s.id}`)">
          <Icon name="offline" :size="16" />
          <div>
            <b>{{ s.itinerary.title }}</b>
            <span class="num">{{ s.saved_at.slice(0, 16).replace('T', ' ') }}</span>
          </div>
        </button>
      </div>
      <p v-else class="trips__nosnap">{{ $t('offline.none') }}</p>
      </template>
    </div>
  </div>
</template>

<style scoped>
/* 顶部「开始规划」与首页主按钮一致：蓝底白字 */
.trips__start { background: var(--mini-primary); color: #ffffff; box-shadow: none; }
/* 空状态「免登录试生成」同款蓝底白字 */
.trips__anon { background: var(--mini-primary); color: #ffffff; box-shadow: none; }
@media (hover: hover) and (pointer: fine) {
  .trips__start:hover { background: var(--mini-primary-deep); }
}
.trips__body { max-width: var(--app-max); margin: 0 auto; padding: 4px 14px calc(var(--tabbar-h) + 6px); }
.trips__list { display: flex; flex-direction: column; gap: 11px; }
.trips__row { display: flex; align-items: stretch; gap: 8px; }
.trips__row .trips__item { flex: 1; min-width: 0; }
.trips__item { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 14px; cursor: pointer; width: 100%; text-align: left; }
.trips__del { flex: none; width: 44px; display: flex; align-items: center; justify-content: center; border: 1px solid var(--line); border-radius: 12px; background: var(--surface); color: var(--text-3); cursor: pointer; transition: all var(--dur-fast); }
@media (hover: hover) and (pointer: fine) {
  .trips__del:hover { color: var(--danger); border-color: var(--danger); background: var(--cinnabar-soft); }
}
.trips__del:disabled { opacity: 0.5; }
.trips__main { display: flex; flex-direction: column; min-width: 0; }
.trips__main b { font-size: 14.5px; color: var(--ink-900); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.trips__main span { font-size: 12px; color: var(--text-3); margin-top: 3px; }
.trips__side { display: flex; align-items: center; gap: 8px; color: var(--text-3); flex: none; }
.trips__empty { display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 30px; color: var(--text-3); font-size: 13px; }
.trips__snaps { display: flex; flex-direction: column; gap: 8px; }
.trips__snap { display: flex; align-items: center; gap: 11px; min-height: 56px; border: 1px solid var(--jade-200); background: var(--jade-050); border-radius: 12px; padding: 10px 13px; cursor: pointer; text-align: left; color: var(--jade-700); }
.trips__snap b { font-size: 13.5px; color: var(--ink-900); display: block; }
.trips__snap span { font-size: 12px; color: var(--text-3); }
.trips__nosnap { font-size: 12.5px; color: var(--text-3); }
</style>
