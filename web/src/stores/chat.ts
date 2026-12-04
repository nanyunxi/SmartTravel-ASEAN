import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { ChatMessage, ConflictOption, Conversation, Segment, SseEvent, SseEventWithId, TimelineNode } from '@/api/types'
import { api, errCode } from '@/api/client'
import { db, nextId, persist } from '@/api/mock/db'
import { useAuthStore } from './auth'
import { useUiStore } from './ui'
import { saveSnapshot } from '@/sw/snapshot'

interface Awaiting {
  kind: 'origin' | 'ask' | 'conflict'
  messageId: number
  slot?: string
  options?: { label_key: string; value: unknown }[]
  conflict?: { options: ConflictOption[]; reason_key: string }
}

export const useChatStore = defineStore('chat', () => {
  const conv = ref<Conversation | null>(null)
  const messages = ref<ChatMessage[]>([])
  const segments = ref<Segment[]>([])
  const timeline = ref<TimelineNode[]>([])
  const streaming = ref(false)
  const currentState = ref('')
  const awaiting = ref<Awaiting | null>(null)
  const streamError = ref(false)
  const lastInput = ref<Parameters<typeof api.sendMessage>[1] | null>(null)
  const seenEventIds = new Set<number>()

  const planCount = computed(() => messages.value.filter(m => m.kind === 'plan').length)

  function loadSegmentsTimeline(convId: number) {
    segments.value = db().segments.filter(s => s.conversation_id === convId)
    timeline.value = db().timeline.filter(t => t.conversation_id === convId).sort((a, b) => a.id - b.id)
  }

  function open(convId?: number) {
    const auth = useAuthStore()
    if (convId) {
      const c = api.getConversation(convId)
      if (c) {
        conv.value = c
        if (c.slots.locale !== auth.locale) {
          c.slots.locale = auth.locale
          api.saveConversation(c)
        }
      } else {
        conv.value = api.createConversation(auth.locale)
      }
    } else {
      conv.value = api.createConversation(auth.locale)
    }
    messages.value = api.getMessages(conv.value.id)
    loadSegmentsTimeline(conv.value.id)
    awaiting.value = null
    streamError.value = false
    currentState.value = ''
    seenEventIds.clear()
    // 恢复未完成的等待态
    const last = messages.value[messages.value.length - 1]
    if (last?.role === 'assistant') {
      if (last.kind === 'ask' && last.ask) awaiting.value = { kind: 'ask', messageId: last.id, slot: last.ask.slot, options: last.ask.options }
      if (last.kind === 'origin') awaiting.value = { kind: 'origin', messageId: last.id }
      if (last.kind === 'conflict' && last.conflict) awaiting.value = { kind: 'conflict', messageId: last.id, conflict: last.conflict }
    }
    // SSE 中途刷新恢复：按 Last-Event-ID 续流（补发 ≤30s + 续跑未完成部分）
    const st = api.getStreamState(conv.value.id)
    if (st?.status === 'streaming') {
      void runStream(api.resumeStream(conv.value.id, st.lastAck))
    }
    return conv.value
  }

  function pushUser(text: string, kind: ChatMessage['kind'] = 'text') {
    const msg: ChatMessage = {
      id: api.newMessageId(), conversation_id: conv.value!.id, role: 'user', kind,
      text, created_at: new Date().toISOString(), segment_id: null
    }
    messages.value.push(msg)
    return msg
  }

  /* 选项卡渲染门槛：ask/conflict/origin 必须等 done{awaiting_user:true} 后才可交互；
     已作答的历史卡片保留展示（选项点击即发下一条消息） */
  function optionsVisible(m: ChatMessage): boolean {
    if (awaiting.value?.messageId === m.id) return true
    return messages.value.some(x => x.id > m.id && x.role === 'user')
  }

  async function runStream(gen: AsyncGenerator<SseEventWithId>, opts: { optimistic?: ChatMessage; draft?: string | null } = {}): Promise<string | null> {
    if (!conv.value || streaming.value) return null
    const ui = useUiStore()
    streamError.value = false
    streaming.value = true
    currentState.value = 'EXTRACT'
    const turnMessages: ChatMessage[] = []
    let explainMsg: ChatMessage | null = null
    let planMsg: ChatMessage | null = null
    const warnings: NonNullable<ChatMessage['warnings']> = []
    const startId = messages.value.length ? messages.value[messages.value.length - 1].id : 0
    let received = 0

    try {
      for await (const ev of gen) {
        if (seenEventIds.has(ev.id)) continue
        seenEventIds.add(ev.id)
        received += 1
        applyEvent(ev)
        api.ackEvent(conv.value.id, ev.id)
      }
    } catch (e) {
      streamError.value = true
      if (received === 0 && opts.optimistic) {
        // 乐观上屏失败回滚，保留草稿；同步移除已落库的同 ID 消息
        api.removeMessage(opts.optimistic.id)
        messages.value = messages.value.filter(m => m.id !== opts.optimistic!.id)
        ui.handleApiError(e)
        return opts.draft ?? null
      }
      ui.handleApiError(e)
      const em: ChatMessage = { id: api.newMessageId(), conversation_id: conv.value.id, role: 'assistant', kind: 'error', text: errCode(e) ?? 'INTERNAL', created_at: new Date().toISOString(), segment_id: null }
      messages.value.push(em)
      api.saveMessage(em)
    } finally {
      streaming.value = false
      currentState.value = ''
      // db 返回同一原始对象，直接赋值不会触发 ref；复制后才能刷新标题与槽位渲染
      const fresh = api.getConversation(conv.value.id)
      if (fresh) conv.value = JSON.parse(JSON.stringify(fresh)) as Conversation
    }
    return null

    function applyEvent(ev: SseEvent) {
      const cid = conv.value!.id
      const base = { conversation_id: cid, role: 'assistant' as const, created_at: new Date().toISOString(), segment_id: null }
      switch (ev.event) {
        case 'state':
          currentState.value = ev.data.state
          break
        case 'slots': {
          const m: ChatMessage = { ...base, id: api.newMessageId(), kind: 'slots', slots: ev.data.slots, missing: ev.data.missing }
          messages.value.push(m); turnMessages.push(m); api.saveMessage(m)
          if (ev.data.missing.includes('origin')) {
            const om: ChatMessage = { ...base, id: api.newMessageId(), kind: 'origin' }
            messages.value.push(om); turnMessages.push(om); api.saveMessage(om)
          }
          break
        }
        case 'ask': {
          const m: ChatMessage = { ...base, id: api.newMessageId(), kind: 'ask', ask: ev.data }
          messages.value.push(m); turnMessages.push(m); api.saveMessage(m)
          break
        }
        case 'conflict': {
          const m: ChatMessage = { ...base, id: api.newMessageId(), kind: 'conflict', conflict: ev.data }
          messages.value.push(m); turnMessages.push(m); api.saveMessage(m)
          break
        }
        case 'plan': {
          const m: ChatMessage = { ...base, id: api.newMessageId(), kind: 'plan', itinerary_id: ev.data.itinerary_id, plan: ev.data.plan }
          messages.value.push(m); turnMessages.push(m); api.saveMessage(m)
          planMsg = m
          break
        }
        case 'explain_delta': {
          if (!explainMsg) {
            explainMsg = { ...base, id: api.newMessageId(), kind: 'explain', text: '', streaming: true }
            messages.value.push(explainMsg); turnMessages.push(explainMsg)
          }
          explainMsg.text = (explainMsg.text ?? '') + ev.data.text
          break
        }
        case 'warning':
          warnings.push({ code: ev.data.code, message: ev.data.message, refs: ev.data.refs })
          break
        case 'locale':
          if (ev.data.action === 'forced_declared') warnings.push({ code: 'LOCALE_MISMATCH', message: '', refs: [] })
          break
        case 'done': {
          if (explainMsg) {
            explainMsg.streaming = false
            explainMsg.warnings = warnings
            api.saveMessage(explainMsg)
          }
          if (planMsg) {
            planMsg.warnings = warnings
            api.saveMessage(planMsg)
            const itin = db().itineraries.find(i => i.id === planMsg!.itinerary_id)
            if (itin) {
              void saveSnapshot(itin)
              if (!timeline.value.some(n => n.type === 'plan_created' && n.message_id === planMsg!.id)) {
                addTimeline('plan_created', planMsg.id, `v1 · ${itin.title}`)
              }
              makeSegment(startId, planMsg.id)
            }
          }
          if (ev.data.awaiting_user) {
            const last = turnMessages[turnMessages.length - 1]
            if (ev.data.await === 'origin' && last) awaiting.value = { kind: 'origin', messageId: last.id }
            else if (last?.kind === 'ask' && last.ask) awaiting.value = { kind: 'ask', messageId: last.id, slot: last.ask.slot, options: last.ask.options }
            else if (last?.kind === 'conflict' && last.conflict) awaiting.value = { kind: 'conflict', messageId: last.id, conflict: last.conflict }
          } else {
            awaiting.value = null
          }
          break
        }
        case 'error':
          streamError.value = true
          break
      }
    }
  }

  function makeSegment(startId: number, endId: number) {
    const cid = conv.value!.id
    if (db().segments.some(s => s.conversation_id === cid && s.start_message_id === startId && s.end_message_id === endId)) return
    const n = db().segments.filter(s => s.conversation_id === cid).length + 1
    const seg: Segment = { id: nextId('segment'), conversation_id: cid, marker: `规划 #${n}`, start_message_id: startId, end_message_id: endId, collapsed: false }
    db().segments.push(seg)
    persist()
    segments.value.push(seg)
    addTimeline('segment_marker', endId, seg.marker)
  }

  function addTimeline(type: TimelineNode['type'], messageId: number, label: string) {
    if (db().timeline.some(n => n.conversation_id === conv.value!.id && n.type === type && n.message_id === messageId && n.label === label)) return
    const node: TimelineNode = { id: nextId('timeline'), conversation_id: conv.value!.id, type, message_id: messageId, label, created_at: new Date().toISOString() }
    db().timeline.push(node)
    persist()
    timeline.value.push(node)
  }

  function sendText(text: string) {
    if (!conv.value) return Promise.resolve(null)
    lastInput.value = { text }
    const optimistic = pushUser(text, 'text')
    return runStream(api.sendMessage(conv.value.id, { text }, optimistic.id), { optimistic, draft: text })
  }
  function chooseOrigin(poiId: number, name: string) {
    if (!conv.value) return Promise.resolve(null)
    awaiting.value = null
    lastInput.value = { choice: { slot: 'origin', value: poiId } }
    const optimistic = pushUser(name, 'choice')
    return runStream(api.sendMessage(conv.value.id, lastInput.value, optimistic.id), { optimistic })
  }
  function answerAsk(slot: string, value: unknown, label: string) {
    if (!conv.value) return Promise.resolve(null)
    awaiting.value = null
    lastInput.value = { choice: { slot, value } }
    const optimistic = pushUser(label, 'choice')
    return runStream(api.sendMessage(conv.value.id, lastInput.value, optimistic.id), { optimistic })
  }
  function chooseConflict(key: 'less' | 'more') {
    const c = awaiting.value?.conflict
    if (!c || !conv.value) return Promise.resolve(null)
    awaiting.value = null
    lastInput.value = { conflictChoice: { key, options: c.options, reason_key: c.reason_key } }
    const optimistic = pushUser(key, 'choice')
    return runStream(api.sendMessage(conv.value.id, lastInput.value, optimistic.id), { optimistic })
  }
  function retryLast() {
    if (lastInput.value && conv.value) return runStream(api.sendMessage(conv.value.id, lastInput.value))
    return Promise.resolve(null)
  }

  function renameSegment(id: number, marker: string) {
    const s = db().segments.find(x => x.id === id)
    if (s) { s.marker = marker; persist() }
    const local = segments.value.find(x => x.id === id)
    if (local) local.marker = marker
  }
  function toggleSegment(id: number) {
    const s = db().segments.find(x => x.id === id)
    if (s) { s.collapsed = !s.collapsed; persist() }
    const local = segments.value.find(x => x.id === id)
    if (local) local.collapsed = !local.collapsed
  }
  function isCollapsed(msgId: number): boolean {
    return segments.value.some(s => s.collapsed && msgId > s.start_message_id && msgId <= s.end_message_id)
  }

  return {
    conv, messages, segments, timeline, streaming, currentState, awaiting, streamError, planCount,
    open, sendText, chooseOrigin, answerAsk, chooseConflict, retryLast, optionsVisible,
    renameSegment, toggleSegment, isCollapsed, addTimeline, loadSegmentsTimeline
  }
})