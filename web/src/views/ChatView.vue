<script setup lang="ts">
import { ref, computed, onMounted, nextTick, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { CHAT_RETURN_KEY } from '@/router'
import { Popup as VanPopup } from 'vant'
import { api } from '@/api/client'
import { useChatStore } from '@/stores/chat'
import { useAuthStore } from '@/stores/auth'
import Icon from '@/components/Icon.vue'
import ChatWindow from '@/components/ChatWindow.vue'
import TimelineRail from '@/components/TimelineRail.vue'

const route = useRoute()
const router = useRouter()
const chat = useChatStore()

const cwRef = ref<InstanceType<typeof ChatWindow> | null>(null)
const showConvList = ref(false)
const showTimeline = ref(false)
const activeNode = ref<number | string | undefined>(undefined)
const conversations = computed(() => api.listConversations())

/* 打开会话：mock 下各步同步完成；真实后端要等网络，失败由错误码中枢提示，不回退到 mock 数据。
   路由归一（/chat/new → /chat/:id）会再次触发本函数：目标就是当前会话时不再重复加载，
   避免与随后的待发送输入抢写消息列表；连续切换会话时只认最后一次 */
let openSeq = 0
async function openConv(id?: number) {
  const seq = ++openSeq
  const raw = route.params.id as string
  const convId = id ?? (raw && raw !== 'new' ? Number(raw) : undefined)
  if (!(convId != null && chat.conv?.id === convId)) await chat.open(convId)
  if (seq !== openSeq) return
  if (chat.conv && router.currentRoute.value.params.id !== String(chat.conv.id)) {
    router.replace(`/chat/${chat.conv.id}`)
  }
  // 首页带来的待发送输入（仅新会话）
  const pending = sessionStorage.getItem('zhiyou.pendingInput')
  if (pending && chat.conv && !chat.messages.length) {
    sessionStorage.removeItem('zhiyou.pendingInput')
    const p = JSON.parse(pending) as { text: string; rhythm: 'relaxed' | 'intensive' }
    if (p.rhythm) {
      chat.conv.slots.rhythm = p.rhythm
      void Promise.resolve(api.saveConversation(chat.conv)).catch(() => { /* 节奏偏好回写失败不打断会话 */ })
    }
    if (p.text) {
      await nextTick()
      await chat.sendText(p.text)
    }
  }
  await nextTick()
  cwRef.value?.scrollBottom()
}

onMounted(async () => {
  /* 直接深链 /chat/new（或刷新）时可能还没有游客令牌：先补一个，
     否则首条消息会因 GUEST_INVALID 回滚、消息不上屏。首页入口已保证，这里兜底深链场景。 */
  const auth = useAuthStore()
  if (!auth.isLoggedIn && !api.hasGuestToken()) {
    await api.guestSession().catch(() => { /* 取令牌失败交由发送链路统一提示 */ })
  }
  openConv()
})
watch(() => route.params.id, (v) => { if (v) openConv() })

function onScrollMsg(messageId: number) {
  const node = [...chat.timeline].reverse().find(n => n.message_id <= messageId)
  activeNode.value = node?.id
}
function jumpTo(messageId: number) {
  cwRef.value?.jumpTo(messageId)
  showTimeline.value = false
}
function newConv() {
  showConvList.value = false
  router.push('/chat/new')
  openConv()
}
function openOther(id: number) {
  showConvList.value = false
  router.push(`/chat/${id}`)
}
/* 返回进入 AI 前的来源页（从哪来回哪去，如从 /trips 进就回 /trips）；
   深链进入无来源记录时回退首页。 */
function goBack() {
  const to = sessionStorage.getItem(CHAT_RETURN_KEY) || '/'
  sessionStorage.removeItem(CHAT_RETURN_KEY)
  void router.push(to)
}
</script>

<template>
  <div class="chatpage">
    <header class="topbar chatpage__top">
      <button class="topbar__back" @click="goBack"><Icon name="back" :size="16" /></button>
      <div class="topbar__title">{{ chat.conv?.title ?? $t('chat.title') }}</div>
      <button class="chatpage__iconbtn" :aria-label="$t('chat.convList')" :title="$t('chat.convList')" @click="showConvList = true"><Icon name="chat" :size="17" /></button>
      <button class="chatpage__iconbtn" :aria-label="$t('chat.newConv')" :title="$t('chat.newConv')" @click="newConv"><Icon name="plus" :size="17" /></button>
      <button class="chatpage__iconbtn chatpage__railtoggle" :aria-label="$t('chat.timeline')" :title="$t('chat.timeline')" @click="showTimeline = true"><Icon name="clock" :size="17" /></button>
    </header>

    <div class="chatpage__cols">
      <main class="chatpage__main">
        <ChatWindow ref="cwRef" mode="fullscreen" @scrollmsg="onScrollMsg" />
      </main>

      <!-- 桌面时间轴（双栏） -->
      <aside class="chatpage__rail card">
        <TimelineRail :nodes="chat.timeline" :active-id="activeNode" @jump="jumpTo" />
      </aside>
    </div>

    <!-- 移动时间轴抽屉 -->
    <van-popup v-model:show="showTimeline" position="right" :style="{ width: '78%', maxWidth: '320px', height: '100%' }">
      <TimelineRail :nodes="chat.timeline" :active-id="activeNode" @jump="jumpTo" />
    </van-popup>

    <!-- 会话列表 -->
    <van-popup v-model:show="showConvList" position="bottom" round>
      <div class="chatpage__convlist">
        <div class="chatpage__convtitle">{{ $t('chat.convList') }}</div>
        <button class="btn btn--primary btn--block" @click="newConv"><Icon name="plus" :size="14" /> {{ $t('chat.newConv') }}</button>
        <div class="chatpage__convs">
          <button v-for="c in conversations" :key="c.id" class="chatpage__conv" :class="{ 'chatpage__conv--on': c.id === chat.conv?.id }" @click="openOther(c.id)">
            <b>{{ c.title }}</b>
            <span class="num">{{ c.last_active_at.slice(0, 16).replace('T', ' ') }}</span>
          </button>
          <div v-if="!conversations.length" class="chatpage__convempty">{{ $t('common.empty') }}</div>
        </div>
      </div>
    </van-popup>
  </div>
</template>

<style scoped>
.chatpage { display: flex; flex-direction: column; height: 100vh; height: 100dvh; background: var(--paper); }
.chatpage__top { flex: none; }
.chatpage__iconbtn {
  width: 44px; height: 44px; border-radius: 11px;
  display: grid; place-items: center; flex: none;
  border: 1px solid transparent;
  background: transparent;
  color: var(--ink-800); cursor: pointer;
  transition: background var(--dur-fast), border-color var(--dur-fast);
}
.chatpage__iconbtn:hover { background: var(--jade-050); border-color: var(--jade-200); }
.chatpage__cols { flex: 1; display: flex; min-height: 0; gap: 14px; max-width: 1200px; width: 100%; margin: 0 auto; padding: 0; }
.chatpage__main { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; max-width: var(--app-max); margin: 0 auto; width: 100%; }
.chatpage__rail { display: none; width: var(--rail-w); flex: none; margin: 14px 14px 14px 0; overflow-y: auto; align-self: flex-start; max-height: calc(100% - 28px); position: sticky; top: 14px; }
@media (min-width: 1100px) {
  .chatpage__rail { display: block; }
  .chatpage__railtoggle { display: none; }
  .chatpage__main { margin: 0; max-width: none; }
  .chatpage__cols { padding: 0 0 0 14px; }
}
.chatpage__convlist { padding: 18px 16px 26px; }
.chatpage__convtitle { font-family: var(--font-display); font-weight: 800; font-size: 17px; margin-bottom: 12px; color: var(--ink-900); }
.chatpage__convs { display: flex; flex-direction: column; gap: 7px; margin-top: 12px; max-height: 44vh; overflow-y: auto; }
.chatpage__conv { display: flex; justify-content: space-between; align-items: center; gap: 10px; min-height: 44px; border: 1px solid var(--line-soft); background: var(--paper); border-radius: 11px; padding: 9px 12px; cursor: pointer; text-align: left; }
.chatpage__conv--on { border-color: var(--jade-400); background: var(--jade-050); }
.chatpage__conv b { font-size: 13.5px; color: var(--ink-900); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chatpage__conv span { font-size: 11.5px; color: var(--text-3); flex: none; }
.chatpage__convempty { text-align: center; color: var(--text-3); font-size: 12.5px; padding: 14px; }
</style>