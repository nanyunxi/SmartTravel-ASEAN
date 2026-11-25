import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { ChatMessage, ConflictOption, Conversation, Locale, Segment, SseEvent, TimelineNode } from '@/api/types'
import { api } from '@/api/client'
import { db, nextId, persist } from '@/api/mock/db'
import { useLocaleStore } from './locale'
import { useUiStore } from './ui'
import { saveSnapshot } from '@/offline/snapshot'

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

  const planCount = computed(() => messages.value.filter(m => m.kind === 'plan').length)

  function loadSegmentsTimeline(convId: number) {
    segments.value = db().segments.filter(s => s.conversation_id === convId)
    timeline.value = db().timeline.filter(t => t.conversation_id === convId).sort((a, b) => a.id - b.id)
  }

  function open(convId?: number) {
    const localeStore = useLocaleStore()
    if (convId) {
      const c = api.getConversation(convId)
      if (c) {
        conv.value = c
        if (c.slots.locale !== localeStore.locale) {
          c.slots.locale = localeStore.locale
          api.saveConversation(c)
        }
      } else {
        conv.value = api.createConversation(localeStore.locale)
      }
    } else {
      conv.value = api.createConversation(localeStore.locale)
    }
    messages.value = api.getMessages(conv.value.id)
    loadSegmentsTimeline(conv.value.id)
    awaiting.value = null
    streamError.value = false
    currentState.value = ''
    // 恢复未完成的等待态
    const last = messages.value[messages.value.length - 1]
    if (last?.role === 'assistant') {
      if (last.kind === 'ask' && last.ask) awaiting.value = { kind: 'ask', messageId: last.id, slot: last.ask.slot, options: last.ask.options }
      if (last.kind === 'origin') awaiting.value = { kind: 'origin', messageId: last.id }
      if (last.kind === 'conflict' && last.conflict) awaiting.value = { kind: 'conflict', messageId: last.id, conflict: last.conflict }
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

  async function consume(input: Parameters<typeof api.sendMessage>[1], userDisplay?: { text: string; kind: ChatMessage['kind'] }) {
    if (!conv.value || streaming.value) return
    const ui = useUiStore()
    streamError.value = false
    if (userDisplay) pushUser(userDisplay.text, userDisplay.kind)
    streaming.value = true
    currentState.value = 'EXTRACT'
    lastInput.value = input
    const turnMessages: ChatMessage[] = []
    let explainMsg: ChatMessage | null = null
    let planMsg: ChatMessage | null = null
    const warnings: NonNullable<ChatMessage['warnings']> = []
    const startId = messages.value.length ? messages.value[messages.value.length - 1].id : 0

    try {
      for await (const ev of api.sendMessage(conv.value.id, input)) {
        applyEvent(ev)
      }
    } catch (e) {
      streamError.value = true
      ui.errToast(e)
      const em: ChatMessage = { id: api.newMessageId(), conversation_id: conv.value.id, role: 'assistant', kind: 'error', text: (e as { code?: string }).code ?? 'INTERNAL', created_at: new Date().toISOString(), segment_id: null }
      messages.value.push(em)
      api.saveMessage(em)
    } finally {
      streaming.value = false
      currentState.value = ''
    }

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
              addTimeline('plan_created', planMsg.id, `v1 · ${itin.title}`)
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
    const n = db().segments.filter(s => s.conversation_id === cid).length + 1
    const seg: Segment = { id: nextId('segment'), conversation_id: cid, marker: `规划 #${n}`, start_message_id: startId, end_message_id: endId, collapsed: false }
    db().segments.push(seg)
    persist()
    segments.value.push(seg)
  }

  function addTimeline(type: TimelineNode['type'], messageId: number, label: string) {
    const node: TimelineNode = { id: nextId('timeline'), conversation_id: conv.value!.id, type, message_id: messageId, label, created_at: new Date().toISOString() }
    db().timeline.push(node)
    persist()
    timeline.value.push(node)
  }

  function sendText(text: string) {
    return consume({ text }, { text, kind: 'text' })
  }
  function chooseOrigin(poiId: number, name: string) {
    awaiting.value = null
    return consume({ choice: { slot: 'origin', value: poiId } }, { text: name, kind: 'choice' })
  }
  function answerAsk(slot: string, value: unknown, label: string) {
    awaiting.value = null
    return consume({ choice: { slot, value } }, { text: label, kind: 'choice' })
  }
  function chooseConflict(key: 'less' | 'more') {
    const c = awaiting.value?.conflict
    if (!c) return
    awaiting.value = null
    return consume({ conflictChoice: { key, options: c.options, reason_key: c.reason_key } }, { text: key, kind: 'choice' })
  }
  function retryLast() {
    if (lastInput.value) return consume(lastInput.value)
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
    open, sendText, chooseOrigin, answerAsk, chooseConflict, retryLast,
    renameSegment, toggleSegment, isCollapsed, addTimeline, loadSegmentsTimeline
  }
})