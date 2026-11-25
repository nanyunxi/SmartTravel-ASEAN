<script setup lang="ts">
import { ref, computed, onMounted, nextTick, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Popup as VanPopup } from 'vant'
import { api } from '@/api/client'
import type { ChatMessage } from '@/api/types'
import { useChatStore } from '@/stores/chat'
import { useAuthStore } from '@/stores/auth'
import { useLocaleStore } from '@/stores/locale'
import { useUiStore } from '@/stores/ui'
import Icon from '@/components/Icon.vue'
import StateProgress from '@/components/StateProgress.vue'
import SlotCard from '@/components/SlotCard.vue'
import AskCard from '@/components/AskCard.vue'
import OriginPicker from '@/components/OriginPicker.vue'
import ConflictCard from '@/components/ConflictCard.vue'
import TimelineRail from '@/components/TimelineRail.vue'
import TrustBadge from '@/components/TrustBadge.vue'

const route = useRoute()
const router = useRouter()
const chat = useChatStore()
const auth = useAuthStore()
const localeStore = useLocaleStore()
const ui = useUiStore()

const input = ref('')
const streamEl = ref<HTMLElement | null>(null)
const showConvList = ref(false)
const showTimeline = ref(false)
const activeNode = ref<number | undefined>(undefined)
const conversations = computed(() => api.listConversations())
const msgEls = new Map<number, HTMLElement>()

function setMsgEl(id: number, el: unknown) {
  if (el) msgEls.set(id, el as HTMLElement)
  else msgEls.delete(id)
}

async function openConv(id?: number) {
  const raw = route.params.id as string
  const convId = id ?? (raw && raw !== 'new' ? Number(raw) : undefined)
  chat.open(convId)
  if (chat.conv && router.currentRoute.value.params.id !== String(chat.conv.id)) {
    router.replace(`/chat/${chat.conv.id}`)
  }
  // 首页带来的待发送输入
  const pending = sessionStorage.getItem('zhiyou.pendingInput')
  if (pending && chat.conv) {
    sessionStorage.removeItem('zhiyou.pendingInput')
    try {
      const p = JSON.parse(pending) as { text: string; rhythm: 'relaxed' | 'intensive' }
      if (p.rhythm) {
        chat.conv.slots.rhythm = p.rhythm
        api.saveConversation(chat.conv)
      }
      if (p.text) {
        await nextTick()
        await chat.sendText(p.text)
        scrollBottom()
      }
    } catch { /* ignore */ }
  }
  await nextTick()
  scrollBottom()
}

onMounted(() => openConv())
watch(() => route.params.id, (v) => { if (v) openConv() })

function scrollBottom() {
  nextTick(() => {
    if (streamEl.value) streamEl.value.scrollTop = streamEl.value.scrollHeight
  })
}
watch(() => chat.messages.length, scrollBottom)
watch(() => chat.messages[chat.messages.length - 1]?.text, scrollBottom)

async function send() {
  const t = input.value.trim()
  if (!t || chat.streaming) return
  input.value = ''
  await chat.sendText(t)
  scrollBottom()
}
async function pickOrigin(poiId: number, name: string) {
  await chat.chooseOrigin(poiId, name)
  scrollBottom()
}
async function answerAsk(slot: string, value: unknown, label: string) {
  await chat.answerAsk(slot, value, label)
  scrollBottom()
}
async function chooseConflict(key: 'less' | 'more') {
  await chat.chooseConflict(key)
  scrollBottom()
}
function jumpTo(messageId: number) {
  const el = msgEls.get(messageId)
  if (el && streamEl.value) {
    el.scrollIntoView({ behavior: 'smooth', block: 'center' })
    showTimeline.value = false
  }
}
function onScroll() {
  if (!streamEl.value || !chat.timeline.length) return
  const mid = streamEl.value.scrollTop + streamEl.value.clientHeight / 2
  let lastMsgId = 0
  for (const [id, el] of msgEls) {
    if (el.offsetTop <= mid) lastMsgId = Math.max(lastMsgId, id)
  }
  const node = [...chat.timeline].reverse().find(n => n.message_id <= lastMsgId)
  activeNode.value = node?.id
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
function planSummary(m: ChatMessage) {
  const p = m.plan
  if (!p) return null
  return {
    days: p.days.length,
    stops: p.days.reduce((s, d) => s + d.stops.length, 0),
    cost: p.days.reduce((s, d) => s + d.cost_cny, 0),
    firstNames: p.days[0]?.stops.slice(0, 3).map(s => localeStore.locale === 'zh-CN' ? s.name_zh : localeStore.locale === 'vi-VN' ? s.name_vi : s.name_en) ?? []
  }
}
function itinStatus(m: ChatMessage) {
  const it = m.itinerary_id ? api.listMyItineraries().find(i => i.id === m.itinerary_id) : null
  return it?.status ?? 'reference_based'
}
const WARN_KEYS: Record<string, string> = {
  UNDERSTANDING_UNCERTAIN: 'chat.understandingUncertain',
  LOCALE_MISMATCH: 'chat.localeMismatch',
  LLM_TIMEOUT: 'chat.llmTimeout',
  MEAL_UNCOVERED: 'chat.mealUncovered',
  FACT_EXPIRED: 'chat.factExpiredWarn',
  MAP_QUOTA_EXCEEDED: 'itinerary.estimatedNote'
}
function segmentOf(msgId: number) {
  return chat.segments.find(s => msgId > s.start_message_id && msgId <= s.end_message_id)
}
function isSegmentStart(m: ChatMessage) {
  const s = segmentOf(m.id)
  return s && s.start_message_id < m.id && !chat.messages.some(x => x.id < m.id && x.id > s.start_message_id && segmentOf(x.id)?.id === s.id)
}
</script>

<template>
  <div class="chatpage" :class="{ 'chatpage--wide': true }">
    <header class="topbar topbar--ink chatpage__top">
      <button class="topbar__back" @click="router.push('/')"><Icon name="back" :size="16" /></button>
      <div class="topbar__title">{{ chat.conv?.title ?? $t('chat.title') }}</div>
      <button class="chatpage__iconbtn" :title="$t('chat.convList')" @click="showConvList = true"><Icon name="chat" :size="16" /></button>
      <button class="chatpage__iconbtn" :title="$t('chat.newConv')" @click="newConv"><Icon name="plus" :size="16" /></button>
      <button class="chatpage__iconbtn chatpage__railtoggle" :title="$t('chat.timeline')" @click="showTimeline = true"><Icon name="clock" :size="16" /></button>
    </header>

    <div class="chatpage__cols">
      <main class="chatpage__main">
        <div ref="streamEl" class="chatpage__stream" @scroll="onScroll">
          <div v-if="!chat.messages.length" class="chatpage__empty">
            <span class="seal seal--lg">游</span>
            <p>{{ $t('chat.empty') }}</p>
          </div>

          <template v-for="m in chat.messages" :key="m.id">
            <!-- 分段头 -->
            <div v-if="isSegmentStart(m)" class="chatpage__seghead">
              <button class="chatpage__segbtn" @click="chat.toggleSegment(segmentOf(m.id)!.id)">
                <Icon name="flag" :size="12" />
                {{ segmentOf(m.id)!.marker }}
                <Icon name="chevron" :size="12" :style="{ transform: segmentOf(m.id)!.collapsed ? 'none' : 'rotate(90deg)' }" />
              </button>
            </div>
            <div v-if="chat.isCollapsed(m.id) && isSegmentStart(m)" class="chatpage__collapsed">{{ $t('chat.collapsed') }}</div>

            <div v-show="!chat.isCollapsed(m.id)" :ref="el => setMsgEl(m.id, el)" class="chatpage__msg">
              <!-- 用户 -->
              <div v-if="m.role === 'user' && m.kind === 'text'" class="chatpage__user">{{ m.text }}</div>
              <div v-else-if="m.role === 'user' && m.kind === 'choice'" class="chatpage__choice">
                <Icon name="check" :size="12" />
                {{ m.text?.startsWith('conflict:') ? $t('chat.choiceConflict') : m.text }}
              </div>

              <!-- 助手卡片 -->
              <SlotCard v-else-if="m.kind === 'slots' && m.slots" :slots="m.slots" :missing="m.missing ?? []" />
              <OriginPicker v-else-if="m.kind === 'origin'" :active="chat.awaiting?.kind === 'origin' && chat.awaiting.messageId === m.id" @pick="pickOrigin" />
              <AskCard v-else-if="m.kind === 'ask' && m.ask" :slot="m.ask.slot" :question-key="m.ask.question_key" :options="m.ask.options" :active="chat.awaiting?.kind === 'ask' && chat.awaiting.messageId === m.id" @answer="answerAsk" />
              <ConflictCard v-else-if="m.kind === 'conflict' && m.conflict" :options="m.conflict.options" :reason-key="m.conflict.reason_key" :active="chat.awaiting?.kind === 'conflict' && chat.awaiting.messageId === m.id" @choose="chooseConflict" />

              <!-- 行程预览 -->
              <div v-else-if="m.kind === 'plan' && planSummary(m)" class="chatpage__plan card">
                <div class="chatpage__planhead">
                  <TrustBadge :status="itinStatus(m)" />
                  <span class="chatpage__plancost num">¥{{ planSummary(m)!.cost }}</span>
                </div>
                <div class="chatpage__planmeta">
                  {{ planSummary(m)!.days }} {{ $t('common.day') }} · {{ $t('itinerary.stops', { n: planSummary(m)!.stops }) }}
                </div>
                <div class="chatpage__planpath">{{ planSummary(m)!.firstNames.join(' → ') }}…</div>
                <button class="btn btn--primary btn--sm chatpage__planbtn" @click="router.push(`/itinerary/${m.itinerary_id}`)">
                  <Icon name="doc" :size="14" /> {{ $t('chat.viewItinerary') }}
                </button>
              </div>

              <!-- 解释文本 -->
              <div v-else-if="m.kind === 'explain'" class="chatpage__explain">
                <div class="chatpage__explainhead"><Icon name="spark" :size="13" /> {{ $t('chat.explainTitle') }}</div>
                <p :class="{ 'stream-caret': m.streaming }">{{ m.text }}</p>
                <div v-if="m.warnings?.length" class="chatpage__warns">
                  <span v-for="w in m.warnings" :key="w.code" class="tag tag--warn">
                    {{ WARN_KEYS[w.code] ? $t(WARN_KEYS[w.code]) : (w.code === 'POI_DROPPED' ? $t('chat.poiDropped') + '：' + w.message : w.message) }}
                  </span>
                </div>
              </div>

              <!-- 错误 -->
              <div v-else-if="m.kind === 'error'" class="chatpage__error">
                <Icon name="warn" :size="15" />
                {{ $t('chat.streamError') }}
                <button class="btn btn--ghost btn--sm" @click="chat.retryLast()">{{ $t('chat.retry') }}</button>
              </div>
            </div>
          </template>

          <div v-if="chat.streaming" class="chatpage__prog">
            <StateProgress :state="chat.currentState" :streaming="chat.streaming" />
          </div>
          <div v-if="chat.awaiting && !chat.streaming" class="chatpage__awaiting">
            <span class="chatpage__awaitdot" /> {{ $t('chat.awaiting') }}
          </div>
        </div>

        <!-- 输入区 -->
        <div v-if="ui.online" class="chatpage__inputbar">
          <textarea
            v-model="input"
            class="chatpage__input"
            rows="1"
            :placeholder="$t('chat.placeholder')"
            :disabled="chat.streaming"
            @keydown.enter.exact.prevent="send"
          />
          <button class="chatpage__send" :disabled="chat.streaming || !input.trim()" @click="send">
            <Icon name="arrow" :size="18" />
          </button>
        </div>
        <div v-else class="offline-banner">{{ $t('app.offlineBanner') }}</div>
      </main>

      <!-- 桌面时间轴 -->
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
  width: 32px; height: 32px; border-radius: 9px;
  display: grid; place-items: center;
  border: 1px solid rgba(255, 255, 255, 0.16);
  background: rgba(255, 255, 255, 0.07);
  color: var(--text-inverse); cursor: pointer;
  transition: background var(--dur-fast);
}
.chatpage__iconbtn:hover { background: rgba(255, 255, 255, 0.15); }
.chatpage__cols { flex: 1; display: flex; min-height: 0; gap: 14px; max-width: 1200px; width: 100%; margin: 0 auto; padding: 0; }
.chatpage__main { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; max-width: var(--app-max); margin: 0 auto; width: 100%; }
.chatpage__stream { flex: 1; overflow-y: auto; padding: 16px 14px 10px; display: flex; flex-direction: column; gap: 12px; scroll-behavior: smooth; }
.chatpage__rail { display: none; width: var(--rail-w); flex: none; margin: 14px 14px 14px 0; overflow-y: auto; align-self: flex-start; max-height: calc(100% - 28px); position: sticky; top: 14px; }
@media (min-width: 1100px) {
  .chatpage__rail { display: block; }
  .chatpage__railtoggle { display: none; }
  .chatpage__main { margin: 0; max-width: none; }
  .chatpage__cols { padding: 0 0 0 14px; }
}
.chatpage__empty { display: flex; flex-direction: column; align-items: center; gap: 12px; margin: auto; color: var(--text-3); font-size: 13px; text-align: center; padding: 20px; }
.chatpage__msg { display: flex; flex-direction: column; }
.chatpage__user {
  align-self: flex-end; max-width: 82%;
  background: linear-gradient(150deg, var(--jade-500), var(--jade-700));
  color: #f4fbf7;
  border-radius: 16px 16px 4px 16px;
  padding: 10px 14px;
  font-size: 14.5px; line-height: 1.6;
  box-shadow: 0 3px 10px rgba(30, 111, 92, 0.3);
  animation: fade-up 0.3s var(--ease-out) both;
}
.chatpage__choice {
  align-self: flex-end; display: inline-flex; align-items: center; gap: 5px;
  font-size: 12px; color: var(--jade-700); font-weight: 700;
  background: var(--jade-100); border-radius: 999px; padding: 4px 12px;
}
.chatpage__seghead { display: flex; justify-content: center; margin-top: 4px; }
.chatpage__segbtn {
  display: inline-flex; align-items: center; gap: 6px;
  border: 1px dashed var(--line); background: var(--paper-2);
  border-radius: 999px; padding: 3px 12px;
  font-size: 11px; font-weight: 700; color: var(--text-2); cursor: pointer;
}
.chatpage__collapsed { text-align: center; font-size: 11.5px; color: var(--text-3); }
.chatpage__plan { padding: 12px 14px; border-left: 3px solid var(--jade-500); animation: fade-up 0.4s var(--ease-out) both; }
.chatpage__planhead { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }
.chatpage__plancost { font-weight: 800; color: var(--gold); }
.chatpage__planmeta { font-size: 12px; color: var(--text-2); font-weight: 700; }
.chatpage__planpath { font-size: 12.5px; color: var(--text-3); margin: 4px 0 10px; }
.chatpage__planbtn { width: 100%; }
.chatpage__explain {
  background: var(--surface); border: 1px solid var(--line-soft);
  border-radius: 16px 16px 16px 4px;
  padding: 12px 14px;
  box-shadow: var(--shadow-1);
  animation: fade-up 0.3s var(--ease-out) both;
}
.chatpage__explainhead { display: flex; align-items: center; gap: 6px; font-size: 11.5px; font-weight: 800; color: var(--jade-700); letter-spacing: 0.05em; margin-bottom: 6px; }
.chatpage__explain p { font-size: 14px; line-height: 1.75; color: var(--text); }
.chatpage__warns { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 9px; }
.chatpage__error { display: flex; align-items: center; gap: 8px; background: var(--cinnabar-soft); color: var(--cinnabar-deep); border-radius: 12px; padding: 10px 12px; font-size: 13px; font-weight: 600; }
.chatpage__prog { position: sticky; bottom: 0; }
.chatpage__awaiting { display: flex; align-items: center; gap: 7px; justify-content: center; font-size: 12px; color: var(--amber-deep); font-weight: 700; padding: 4px; }
.chatpage__awaitdot { width: 8px; height: 8px; border-radius: 50%; background: var(--amber); animation: pulse-dot 1.1s infinite; }
.chatpage__inputbar {
  flex: none; display: flex; gap: 9px; align-items: flex-end;
  padding: 10px 12px calc(10px + env(safe-area-inset-bottom));
  background: color-mix(in srgb, var(--surface) 94%, transparent);
  backdrop-filter: blur(12px);
  border-top: 1px solid var(--line-soft);
}
.chatpage__input {
  flex: 1; border: 1.5px solid var(--line); border-radius: 14px;
  padding: 10px 13px; font-size: 14.5px; font-family: inherit;
  resize: none; outline: none; background: var(--paper); color: var(--text);
  max-height: 96px; line-height: 1.5;
  transition: border-color var(--dur-fast);
}
.chatpage__input:focus { border-color: var(--jade-500); }
.chatpage__send {
  width: 44px; height: 44px; border-radius: 14px; border: none;
  background: linear-gradient(150deg, var(--jade-500), var(--jade-700));
  color: #f4fbf7; display: grid; place-items: center; cursor: pointer;
  box-shadow: 0 3px 10px rgba(30, 111, 92, 0.35);
  transition: transform var(--dur-fast), opacity var(--dur-fast);
  flex: none;
}
.chatpage__send:hover:not(:disabled) { transform: translateY(-1px); }
.chatpage__send:disabled { opacity: 0.45; cursor: default; }
.chatpage__convlist { padding: 18px 16px 26px; }
.chatpage__convtitle { font-family: var(--font-display); font-weight: 900; font-size: 17px; margin-bottom: 12px; color: var(--ink-900); }
.chatpage__convs { display: flex; flex-direction: column; gap: 7px; margin-top: 12px; max-height: 44vh; overflow-y: auto; }
.chatpage__conv { display: flex; justify-content: space-between; align-items: center; gap: 10px; border: 1px solid var(--line-soft); background: var(--paper); border-radius: 11px; padding: 10px 12px; cursor: pointer; text-align: left; }
.chatpage__conv--on { border-color: var(--jade-400); background: var(--jade-050); }
.chatpage__conv b { font-size: 13px; color: var(--ink-900); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chatpage__conv span { font-size: 10.5px; color: var(--text-3); flex: none; }
.chatpage__convempty { text-align: center; color: var(--text-3); font-size: 12.5px; padding: 14px; }
</style>