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
   路由归一（/chat/new → /chat/:id）会再次触发本函数，因此有三道保护，缺一不可：
   1) 目标就是当前会话时不重复 open()——重载会拿服务端快照覆盖刚乐观上屏的用户消息；
   2) 正在流式中不重载——正在写的会话不能被 DB 快照冲掉；
   3) 首页待发送输入只消费一次（pendingConsumed 锁）。 */
const PENDING_KEY = 'zhiyou.pendingInput'
let openSeq = 0
let pendingConsumed = false

async function openConv(id?: number) {
  const raw = route.params.id as string
  const convId = id ?? (raw && raw !== 'new' ? Number(raw) : undefined)
  // 流式中且目标就是当前会话：直接返回，不重载（否则消息列表被 DB 快照替换）
  if (chat.streaming && convId != null && chat.conv?.id === convId) return
  const seq = ++openSeq
  if (!(convId != null && chat.conv?.id === convId)) await chat.open(convId)
  if (seq !== openSeq) return
  if (chat.conv && router.currentRoute.value.params.id !== String(chat.conv.id)) {
    router.replace(`/chat/${chat.conv.id}`)
  }
  await consumePendingInput()
  await nextTick()
  cwRef.value?.scrollBottom()
}

/* 首页带来的待发送输入：只消费一次。
   旧实现用「新会话且 messages 为空」把关，但路由归一（或会话重载）会先把历史消息填进来，
   首条待发内容就永远发不出去；而它若被重复消费，又会重复发送。改成纯一次性锁，
   且发送前确认会话就绪、且不处于流式中。 */
async function consumePendingInput() {
  if (pendingConsumed) return
  const raw = sessionStorage.getItem(PENDING_KEY)
  if (!raw) return
  if (!chat.conv) return            // 会话还没就绪：不置锁，留给下一次 openConv
  pendingConsumed = true
  sessionStorage.removeItem(PENDING_KEY)
  /* action 可选：首页五个入口传结构化参数（intent/scope/city），老路径没有这个字段 */
  const p = JSON.parse(raw) as { text: string; rhythm: 'relaxed' | 'intensive'; action?: { intent?: string; scope?: string; city?: string } }
  if (p.rhythm) {
    chat.conv.slots.rhythm = p.rhythm
    void Promise.resolve(api.saveConversation(chat.conv)).catch(() => { /* 节奏偏好回写失败不打断会话 */ })
  }
  await waitIdle()
  await nextTick()
  if (p.action) {
    /* 结构化入口：不发自然语言，直接把 action 交给后端推荐分支 */
    await chat.sendAction(p.action)
  } else if (p.text) {
    await chat.sendText(p.text)
  }
  await nextTick()
  cwRef.value?.scrollBottom()
}

/* 等当前流结束：发送前必须等，否则第二条消息会被 streaming 守卫挡掉（用户点了没反应）。
   加超时兜底：流若因连接半开而孤儿化（streaming 永不回落），这里等满上限后强制放行并
   复位 streaming——否则用户会永远「点了发送毫无反应」，这是实测到的真实故障。 */
const IDLE_WAIT_MS = 95_000
function waitIdle(): Promise<void> {
  if (!chat.streaming) return Promise.resolve()
  return new Promise<void>(resolve => {
    let timer: ReturnType<typeof setTimeout> | undefined
    const stop = watch(() => chat.streaming, v => {
      if (!v) { stop(); if (timer !== undefined) clearTimeout(timer); resolve() }
    })
    timer = setTimeout(() => {
      stop()
      if (chat.streaming) chat.resetStreaming()
      resolve()
    }, IDLE_WAIT_MS)
    if (!chat.streaming) { stop(); if (timer !== undefined) clearTimeout(timer); resolve() }   // 注册 watch 的瞬间可能已经结束了
  })
}

onMounted(async () => {
  /* 直接深链 /chat/new（或刷新）时可能还没有游客令牌：先补一个，
     否则首条消息会因 GUEST_INVALID 回滚、消息不上屏。首页入口已保证，这里兜底深链场景。 */
  const auth = useAuthStore()
  if (!auth.isLoggedIn && !api.hasGuestToken()) {
    await api.guestSession().catch(() => { /* 取令牌失败交由发送链路统一提示 */ })
  }
  void openConv()
})
watch(() => route.params.id, (v) => {
  if (!v) return
  /* 路由归一（/chat/:id → 同一个 id）不再触发完整 open；流式中也不重载——
     流式期间换会话会让本轮事件写进另一个会话的消息列表。 */
  if (chat.streaming) return
  void openConv()
})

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
  /* 流式期间不换会话：本轮的 SSE 事件会用 conv.value.id 落库，
     中途切走会把事件写进新会话（消息串台）。等这轮结束再点。 */
  if (chat.streaming) return
  const alreadyNew = route.params.id === 'new'
  void router.push('/chat/new')
  /* 已在 /chat/new 时 push 不变更路由，watch 不会触发，这里手动开；
     否则交给 watch —— 两处都调用会创建两个会话（旧实现的真实缺陷）。 */
  if (alreadyNew) {
    pendingConsumed = false
    void openConv()
  }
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