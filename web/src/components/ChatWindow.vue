<script setup lang="ts">
import { ref, watch, nextTick, onMounted, onUnmounted, computed } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import type { ChatMessage } from '@/api/types'
import { api } from '@/api/client'
import { useChatStore } from '@/stores/chat'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import Icon from './Icon.vue'
import StateProgress from './StateProgress.vue'
import SlotCard from './SlotCard.vue'
import AskCard from './AskCard.vue'
import OriginPicker from './OriginPicker.vue'
import ConflictCard from './ConflictCard.vue'
import ContentLocaleNotice from './ContentLocaleNotice.vue'
import TrustBadge from './TrustBadge.vue'

const props = withDefaults(defineProps<{ mode?: 'fullscreen' | 'sheet'; guestGate?: boolean; greeting?: string; quickAsks?: string[] }>(), { mode: 'fullscreen', guestGate: false, greeting: '', quickAsks: () => [] })
const emit = defineEmits<{ expand: []; needLogin: []; scrollmsg: [messageId: number] }>()

const router = useRouter()
const { tm, t, te } = useI18n()
const chat = useChatStore()
const auth = useAuthStore()
const ui = useUiStore()
const examples = computed(() => tm('chat.examples') as string[])

/* 选择回执：choice:origin / choice:days … 转成人话，避免把协议字串暴露给用户 */
function choiceText(raw?: string) {
  if (!raw) return ''
  if (raw.startsWith('conflict:')) return t('chat.choiceConflict')
  if (!raw.startsWith('choice:')) return raw
  const key = 'chat.choice' + raw.slice(7).replace(/^\w/, c => c.toUpperCase())
  return te(key) ? t(key) : t('chat.choiceGeneric')
}

const input = ref('')
const streamEl = ref<HTMLElement | null>(null)
const msgEls = new Map<number, HTMLElement>()

function setMsgEl(id: number, el: unknown) {
  if (el) {
    const node = el as HTMLElement
    node.dataset.msgid = String(id)
    msgEls.set(id, node)
    io?.observe(node)
  } else {
    const old = msgEls.get(id)
    if (old) io?.unobserve(old)
    msgEls.delete(id)
  }
}

/* 时间轴滚动高亮：IntersectionObserver（设计文档 §11.3） */
let io: IntersectionObserver | null = null
onMounted(() => {
  io = new IntersectionObserver(entries => {
    let best = 0
    for (const en of entries) {
      if (en.isIntersecting) best = Math.max(best, Number((en.target as HTMLElement).dataset.msgid))
    }
    if (best) emit('scrollmsg', best)
  }, { root: streamEl.value, rootMargin: '-35% 0px -55% 0px', threshold: 0 })
  for (const el of msgEls.values()) io.observe(el)
})
onUnmounted(() => { io?.disconnect(); io = null })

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
  if (props.guestGate && !auth.isLoggedIn) {
    emit('needLogin')
    return
  }
  input.value = ''
  const failedDraft = await chat.sendText(t)
  if (failedDraft != null) input.value = failedDraft
  scrollBottom()
}
async function useExample(ex: string) {
  if (chat.streaming) return
  if (props.guestGate && !auth.isLoggedIn) {
    emit('needLogin')
    return
  }
  const failedDraft = await chat.sendText(ex)
  if (failedDraft != null) input.value = failedDraft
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
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' })
}
function planSummary(m: ChatMessage) {
  const p = m.plan
  if (!p) return null
  return {
    days: p.days.length,
    stops: p.days.reduce((s, d) => s + d.stops.length, 0),
    cost: p.days.reduce((s, d) => s + d.cost_cny, 0),
    firstNames: p.days[0]?.stops.slice(0, 3).map(s => auth.locale === 'zh-CN' ? s.name_zh : auth.locale === 'vi-VN' ? s.name_vi : auth.locale === 'th-TH' ? s.name_th : s.name_en) ?? []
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
function viewItinerary(m: ChatMessage) {
  router.push(`/itinerary/${m.itinerary_id}`)
}

defineExpose({ jumpTo, scrollBottom })
</script>

<template>
  <div class="cw" :class="{ 'cw--sheet': mode === 'sheet' }">
    <div ref="streamEl" class="cw__stream">
      <!-- 泰语界面：对话里的解释与行程内容回退 en，有内容时在顶部持久提示 -->
      <ContentLocaleNotice v-if="chat.messages.length" />
      <div v-if="!chat.messages.length" class="cw__empty">
        <!-- 悬浮助手首屏：助手主动发问 + 快捷问题（点击直接作为用户消息发送） -->
        <template v-if="greeting">
          <div class="cw__greet">{{ greeting }}</div>
          <div class="cw__examples">
            <button v-for="(ex, i) in quickAsks" :key="i" class="cw__example" @click="useExample(ex)">{{ ex }}</button>
          </div>
        </template>
        <template v-else>
          <span class="seal seal--lg">游</span>
          <p>{{ $t('chat.empty') }}</p>
          <div class="cw__examples">
            <button v-for="(ex, i) in examples" :key="i" class="cw__example" @click="useExample(ex)">{{ ex }}</button>
          </div>
        </template>
      </div>

      <template v-for="m in chat.messages" :key="m.id">
        <!-- 分段头 -->
        <div v-if="isSegmentStart(m)" class="cw__seghead">
          <button class="cw__segbtn" @click="chat.toggleSegment(segmentOf(m.id)!.id)">
            <Icon name="flag" :size="12" />
            {{ segmentOf(m.id)!.marker }}
            <Icon name="chevron" :size="12" :style="{ transform: segmentOf(m.id)!.collapsed ? 'none' : 'rotate(90deg)' }" />
          </button>
        </div>
        <div v-if="chat.isCollapsed(m.id) && isSegmentStart(m)" class="cw__collapsed">{{ $t('chat.collapsed') }}</div>

        <div v-show="!chat.isCollapsed(m.id)" :ref="el => setMsgEl(m.id, el)" class="cw__msg anim-fade-up">
          <!-- 用户 -->
          <div v-if="m.role === 'user' && m.kind === 'text'" class="cw__user">{{ m.text }}</div>
          <div v-else-if="m.role === 'user' && m.kind === 'choice'" class="cw__choice">
            <Icon name="check" :size="12" />
            {{ choiceText(m.text) }}
          </div>

          <!-- 助手卡片 -->
          <SlotCard v-else-if="m.kind === 'slots' && m.slots" :slots="m.slots" :missing="m.missing ?? []" />
          <OriginPicker v-else-if="m.kind === 'origin' && chat.optionsVisible(m)" :active="chat.awaiting?.kind === 'origin' && chat.awaiting.messageId === m.id" @pick="pickOrigin" />
          <AskCard v-else-if="m.kind === 'ask' && m.ask && chat.optionsVisible(m)" :slot="m.ask.slot" :question-key="m.ask.question_key" :options="m.ask.options" :active="chat.awaiting?.kind === 'ask' && chat.awaiting.messageId === m.id" @answer="answerAsk" />
          <ConflictCard v-else-if="m.kind === 'conflict' && m.conflict && chat.optionsVisible(m)" :options="m.conflict.options" :reason-key="m.conflict.reason_key" :active="chat.awaiting?.kind === 'conflict' && chat.awaiting.messageId === m.id" @choose="chooseConflict" />

          <!-- 行程预览 -->
          <div v-else-if="m.kind === 'plan' && planSummary(m)" class="cw__plan card">
            <div class="cw__planhead">
              <TrustBadge :status="itinStatus(m)" />
              <span class="cw__plancost num">¥{{ planSummary(m)!.cost }}</span>
            </div>
            <div class="cw__planmeta">
              {{ planSummary(m)!.days }} {{ $t('common.day') }} · {{ $t('itinerary.stops', { n: planSummary(m)!.stops }) }}
            </div>
            <div class="cw__planpath">{{ planSummary(m)!.firstNames.join(' → ') }}…</div>
            <button class="btn btn--primary btn--sm cw__planbtn" @click="viewItinerary(m)">
              <Icon name="doc" :size="14" /> {{ $t('chat.viewItinerary') }}
            </button>
          </div>

          <!-- 解释文本（逐块淡入） -->
          <div v-else-if="m.kind === 'explain'" class="cw__explain">
            <div class="cw__explainhead"><Icon name="spark" :size="13" /> {{ $t('chat.explainTitle') }}</div>
            <p :class="{ 'stream-caret': m.streaming }">{{ m.text }}</p>
            <div v-if="m.warnings?.length" class="cw__warns">
              <span v-for="w in m.warnings" :key="w.code" class="tag tag--warn">
                {{ WARN_KEYS[w.code] ? $t(WARN_KEYS[w.code]) : (w.code === 'POI_DROPPED' ? $t('chat.poiDropped') + ' · ' + w.message : w.message) }}
              </span>
            </div>
          </div>

          <!-- 错误 -->
          <div v-else-if="m.kind === 'error'" class="cw__error">
            <Icon name="warn" :size="15" />
            {{ $t('chat.streamError') }}
            <button class="btn btn--ghost btn--sm" @click="chat.retryLast()">{{ $t('chat.retry') }}</button>
          </div>

          <!-- 追问轮的警告：真实后端在 ask / origin 轮也会发 warning，这些消息没有解释块可挂 -->
          <div v-if="m.warnings?.length && m.kind !== 'explain' && m.kind !== 'plan' && m.kind !== 'error'" class="cw__warns">
            <span v-for="w in m.warnings" :key="w.code" class="tag tag--warn">
              {{ WARN_KEYS[w.code] ? $t(WARN_KEYS[w.code]) : w.message }}
            </span>
          </div>
        </div>
      </template>

      <div v-if="chat.streaming" class="cw__prog">
        <StateProgress :state="chat.currentState" :streaming="chat.streaming" />
      </div>
      <div v-if="chat.awaiting && !chat.streaming" class="cw__awaiting">
        <span class="cw__awaitdot" /> {{ $t('chat.awaiting') }}
      </div>
    </div>

    <!-- 输入区（离线隐藏） -->
    <div v-if="ui.online" class="cw__inputbar">
      <textarea
        v-model="input"
        class="cw__input"
        rows="1"
        :placeholder="$t('chat.placeholder')"
        :disabled="chat.streaming"
        @keydown.enter.exact.prevent="send"
      />
      <button class="cw__send" :disabled="chat.streaming || !input.trim()" @click="send">
        <Icon name="arrow" :size="18" />
      </button>
    </div>
    <div v-else class="offline-banner">{{ $t('app.offlineBanner') }}</div>
  </div>
</template>

<style scoped>
.cw { display: flex; flex-direction: column; height: 100%; min-height: 0; }
.cw__stream { flex: 1; overflow-y: auto; padding: 16px 14px calc(84px + env(safe-area-inset-bottom, 0px)); display: flex; flex-direction: column; gap: 12px; scroll-behavior: smooth; }
.cw--sheet .cw__stream { padding: 12px 12px 8px; }
.cw__empty { display: flex; flex-direction: column; align-items: center; gap: 12px; margin: auto; color: var(--text-3); font-size: 13px; text-align: center; padding: 20px; }
/* 助手主动发问的气泡（assistant 首屏用） */
.cw__greet {
  align-self: flex-start; max-width: 82%;
  background: var(--surface);
  border: 1px solid var(--line-soft);
  border-radius: 4px 16px 16px 16px;
  padding: 10px 14px;
  color: var(--text); font-size: 14.5px; font-weight: 600; line-height: 1.5;
  text-align: left;
  box-shadow: var(--mini-shadow-1);
}
.cw__examples { display: flex; flex-direction: column; gap: 7px; width: 100%; max-width: 340px; }
.cw__example {
  display: inline-flex; align-items: center;
  border: 1px solid var(--jade-200); background: var(--jade-050);
  color: var(--jade-700); border-radius: 999px;
  padding: 8px 14px; min-height: 44px; font-size: 12.5px; cursor: pointer; text-align: left;
  transition: all var(--dur-fast);
}
.cw__example:hover { background: var(--jade-100); border-style: solid; }
.cw__msg { display: flex; flex-direction: column; }
.cw__user {
  align-self: flex-end; max-width: 82%;
  background: var(--jade-600);
  color: var(--text-inverse);
  border-radius: 16px 16px 4px 16px;
  padding: 10px 14px;
  font-size: 14.5px; line-height: 1.6;
  box-shadow: 0 3px 10px rgba(20, 49, 58, 0.14);
}
.cw__choice {
  align-self: flex-end; display: inline-flex; align-items: center; gap: 5px;
  font-size: 12px; color: var(--jade-700); font-weight: 700;
  background: var(--jade-100); border-radius: 999px; padding: 4px 12px;
}
.cw__seghead { display: flex; justify-content: center; margin-top: 4px; }
.cw__segbtn {
  display: inline-flex; align-items: center; gap: 6px;
  border: 1px solid var(--line-strong); background: var(--paper-2);
  border-radius: 999px; padding: 6px 14px; min-height: 44px;
  font-size: 12px; font-weight: 700; color: var(--text-2); cursor: pointer;
}
.cw__collapsed { text-align: center; font-size: 12px; color: var(--text-3); }
.cw__plan { padding: 12px 14px; background: var(--jade-050); border-color: var(--jade-200); box-shadow: none; }
.cw__planhead { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }
.cw__plancost { font-weight: 800; color: var(--ink-900); }
.cw__planmeta { font-size: 12px; color: var(--text-2); font-weight: 700; }
.cw__planpath { font-size: 12.5px; color: var(--text-3); margin: 4px 0 10px; }
.cw__planbtn { width: 100%; }
.cw__explain {
  background: var(--surface); border: 1px solid var(--line-soft);
  border-radius: 16px 16px 16px 4px;
  padding: 12px 14px;
  box-shadow: var(--shadow-1);
}
.cw__explainhead { display: flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 800; color: var(--jade-700); letter-spacing: 0.03em; margin-bottom: 6px; }
.cw__explain p { font-size: 14px; line-height: 1.75; color: var(--text); }
.cw__warns { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 9px; }
.cw__error { display: flex; align-items: center; gap: 8px; background: var(--cinnabar-soft); color: var(--cinnabar-deep); border-radius: 12px; padding: 10px 12px; font-size: 13px; font-weight: 600; }
.cw__prog { position: sticky; bottom: 0; }
.cw__awaiting { display: flex; align-items: center; gap: 7px; justify-content: center; font-size: 12px; color: var(--amber-deep); font-weight: 700; padding: 4px; }
.cw__awaitdot { width: 8px; height: 8px; border-radius: 50%; background: var(--amber); }
/* AI 输入胶囊：与底部导航 float-capsule 同款毛玻璃材质（双圆角 32 / 70% 半透明 / blur 20 / inset 描边）。
   悬浮在底部 safe+8，左右 12，聊天流通过 padding-bottom 给它留位。 */
.cw__inputbar {
  flex: none; display: flex; gap: 9px; align-items: flex-end;
  position: fixed;
  left: 12px; right: 12px;
  bottom: calc(env(safe-area-inset-bottom, 0px) + 8px);
  z-index: 60;
  width: auto;
  margin-inline: auto;
  max-width: calc(var(--app-max) - 24px);
  min-height: 64px;
  padding: 10px 12px;
  border: 0;
  border-radius: 32px;
  background: rgba(255, 255, 255, 0.94);
  background: color-mix(in srgb, var(--mini-surface) 94%, transparent);
  box-shadow: var(--mini-shadow-2), inset 0 0 0 1px var(--mini-line);
}
@supports ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  .cw__inputbar {
    background: rgba(255, 255, 255, 0.7);
    background: color-mix(in srgb, var(--mini-surface) 70%, transparent);
    -webkit-backdrop-filter: blur(20px) saturate(180%);
    backdrop-filter: blur(20px) saturate(180%);
  }
}
/* sheet 模式（AssistantFab 内嵌面板）：不悬浮，去掉底部/横向定位，避免脱离面板 */
.cw--sheet .cw__inputbar {
  position: static;
  left: auto; right: auto; bottom: auto;
  width: 100%; max-width: none; margin: 0;
  border-radius: 24px;
}
.cw__input {
  flex: 1; border: 0; border-radius: 22px;
  padding: 11px 14px; font-size: 14.5px; font-family: inherit;
  resize: none; outline: none; background: transparent; color: var(--text);
  max-height: 96px; line-height: 1.5;
  transition: background var(--dur-fast);
}
.cw__input::placeholder { color: var(--text-3); }
.cw__input:focus { background: rgba(255, 255, 255, 0.35); }
.cw__send {
  width: 44px; height: 44px; border-radius: 50%; border: 0;
  background: var(--jade-600);
  color: var(--text-inverse); display: grid; place-items: center; cursor: pointer;
  box-shadow: 0 3px 10px rgba(20, 49, 58, 0.16);
  transition: transform var(--dur-fast), opacity var(--dur-fast);
  flex: none;
}
.cw__send:hover:not(:disabled) { transform: translateY(-1px); }
.cw__send:disabled {
  background: var(--jade-100);
  color: var(--jade-700);
  box-shadow: none;
  opacity: 1;
  cursor: default;
}
</style>