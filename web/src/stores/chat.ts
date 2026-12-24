import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { ChatMessage, ConflictOption, Conversation, Locale, Segment, SseEvent, SseEventWithId, TimelineNode } from '@/api/types'
import { USE_HTTP, api, errCode } from '@/api/client'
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

  /* 分段 / 时间轴：mock 读本地库；真实后端 GET /conversations/{id}/segments 与 /timeline */
  async function loadSegmentsTimeline(convId: number) {
    segments.value = await api.listSegments(convId)
    timeline.value = await api.listTimeline(convId)
  }

  let openSeq = 0

  /* 打开会话。mock 下各步同步完成；真实后端要等网络，调用方须 await。
     请求失败交给错误码中枢提示，会话保持为空，不回退到 mock 数据。
     连续切换会话时只认最后一次：较慢的旧请求不覆盖当前会话。 */
  async function open(convId?: number) {
    const auth = useAuthStore()
    const seq = ++openSeq
    try {
      let opened: Conversation
      if (convId) {
        const c = await api.getConversation(convId)
        if (seq !== openSeq) return null
        if (c) {
          if (c.slots.locale !== auth.locale) {
            c.slots.locale = auth.locale
            void Promise.resolve(api.saveConversation(c)).catch(() => { /* 语种回写失败不打断打开 */ })
          }
          opened = c
        } else {
          opened = await api.createConversation(auth.locale)
        }
      } else {
        opened = await api.createConversation(auth.locale)
      }
      if (seq !== openSeq) return null
      /* 三个附属请求都容错：会话若在打开后立刻变得不可访问（换账号、会话被删），
         任何一个抛异常都会让整个 open 失败，用户看到的是「无权访问」红字。
         主数据 messages 拿不到可以空，segments/timeline 拿不到可以空——
         它们都是可选装饰，不该阻断会话打开。 */
      /* 用 Promise.resolve 包一层：mock 实现是同步返回数组（MaybePromise），
         直接 .catch 在类型上不成立。 */
      const [msgs, segs, nodes] = await Promise.all([
        Promise.resolve(api.getMessages(opened.id)).catch(() => [] as ChatMessage[]),
        Promise.resolve(api.listSegments(opened.id)).catch(() => [] as Segment[]),
        Promise.resolve(api.listTimeline(opened.id)).catch(() => [] as TimelineNode[])
      ])
      if (seq !== openSeq) return null
      conv.value = opened
      /* 乐观上屏的消息必须保住：首条消息刚落库有延迟（甚至落库失败但流已在跑），
         这里若直接 `messages.value = msgs`，用户刚发的气泡会凭空消失，
         表现为「发了消息没反应、刷新后才出现」。规则：服务端没有同 id、
         且不是「最后一条同角色同文本」的乐观消息，追加到末尾（它们是本轮最新的）。 */
      const optimistic = messages.value.filter(m => m.optimistic && m.conversation_id === opened.id)
      if (optimistic.length) {
        const tail = msgs.slice(-8)
        const keep = optimistic.filter(m =>
          !msgs.some(x => x.id === m.id) &&
          !tail.some(x => x.role === m.role && x.text === m.text))
        messages.value = keep.length ? [...msgs, ...keep] : msgs
      } else {
        messages.value = msgs
      }
      segments.value = segs
      timeline.value = nodes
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
      const st = api.getStreamState(opened.id)
      if (st?.status === 'streaming') void runStream(api.resumeStream(opened.id, st.lastAck))
      else markInterrupted(opened.id)
      return opened
    } catch (e) {
      if (seq === openSeq) useUiStore().handleApiError(e)
      return null
    }
  }

  /* 真实后端：上一轮没收到终止事件就中断了（流式恢复记录还在），且已超出补发窗口，不再自动续流。
     留一条可重试的错误消息，重试沿用记录里的原始输入。mock 没有这条记录，不受影响。 */
  function markInterrupted(convId: number) {
    const input = api.pendingStreamInput(convId)
    if (!input) return
    lastInput.value = input
    streamError.value = true
    messages.value.push({ id: api.newMessageId(), conversation_id: convId, role: 'assistant', kind: 'error', text: 'STREAM_INTERRUPTED', created_at: new Date().toISOString(), segment_id: null })
  }

  function pushUser(text: string, kind: ChatMessage['kind'] = 'text') {
    const msg: ChatMessage = {
      id: api.newMessageId(), conversation_id: conv.value!.id, role: 'user', kind,
      text, created_at: new Date().toISOString(), segment_id: null,
      /* 乐观上屏：服务端尚未返回这条消息。open() 重载会话时据此保留它，
         避免「首页/路由归一触发的重新加载」把刚发的消息冲掉。 */
      optimistic: true
    }
    messages.value.push(msg)
    return msg
  }

  /* 出发地候选卡是否仍处于可交互状态：只有最后一张 origin 卡且仍是当前等待项 */
  function chat_originActive(m: ChatMessage): boolean {
    return awaiting.value?.kind === 'origin' && awaiting.value.messageId === m.id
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

    /* 去重集合只对「同一条流」有效：服务端的 SSE id 是**每轮请求从 1 重新计数**的
       （Last-Event-ID 续流也只在同一轮内使用）。跨轮沿用会把下一轮全部事件当成重复
       丢弃——表现为「后台有输出、前端不刷新就看不到」。 */
    seenEventIds.clear()

    /* 首字节反馈：LLM 抽取实测 10 秒以上，这段时间后端一个事件都不发，
       SSE 也没有「已连接」事件——前端无从区分「在生成」与「卡死了」。
       先放一个空流式气泡，收到第一个实质性事件即移除（done/异常时兜底移除），
       用户立刻看到「正在理解…」，不必刷新页面确认。 */
    const placeholder: ChatMessage = {
      id: api.newMessageId(), conversation_id: conv.value.id, role: 'assistant',
      kind: 'text', text: '', streaming: true, created_at: new Date().toISOString(), segment_id: null
    }
    messages.value.push(placeholder)

    try {
      for await (const ev of gen) {
        if (seenEventIds.has(ev.id)) continue
        seenEventIds.add(ev.id)
        received += 1
        /* 收到实质事件（ask/slots/plan/explain_delta/done/error…）就撤掉占位；
           state/tool/locale/warning 只是过程标记，不影响占位是否还需要。 */
        if (ev.event !== 'state' && ev.event !== 'tool' && ev.event !== 'locale' && ev.event !== 'warning') {
          dropPlaceholder()
        }
        applyEvent(ev)
        api.ackEvent(conv.value.id, ev.id)
      }
    } catch (e) {
      streamError.value = true
      dropPlaceholder()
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
      dropPlaceholder()
      /* 本轮已经收到事件 → 用户消息必然已落库（sendMessage 在开流前先保存），
         乐观标记只用于「流还没跑起来」这段窗口。及时清掉，避免后续 open()
         把已落库的消息按乐观规则再追加一遍造成重复气泡。 */
      if (received > 0) {
        for (const m of messages.value) if (m.optimistic) m.optimistic = false
      }
      // db 返回同一原始对象，直接赋值不会触发 ref；复制后才能刷新标题与槽位渲染
      const fresh = api.currentConversation(conv.value.id)
      if (fresh) conv.value = JSON.parse(JSON.stringify(fresh)) as Conversation
      else if (USE_HTTP) {
        /* 真实后端下会话缓存可能还没建立（首轮 /chat/new 直接发送）：补拉一次，
           保证标题与槽位是服务端最新值，下次进入不必等刷新。只补一次，失败即放弃。 */
        const cid = conv.value.id
        void Promise.resolve(api.getConversation(cid)).then(c => {
          if (c && conv.value?.id === cid) conv.value = JSON.parse(JSON.stringify(c)) as Conversation
        }).catch(() => { /* 补拉失败不影响本条消息，已经上屏了 */ })
      }
    }
    return null

    function dropPlaceholder() {
      if (!messages.value.some(m => m.id === placeholder.id)) return
      messages.value = messages.value.filter(m => m.id !== placeholder.id)
    }

    function applyEvent(ev: SseEvent) {
      const cid = conv.value!.id
      const base = { conversation_id: cid, role: 'assistant' as const, created_at: new Date().toISOString(), segment_id: null }
      switch (ev.event) {
        case 'state':
          currentState.value = ev.data.state
          break
        case 'slots': {
          /* 「我理解到的需求」在会话里只应有一张，且必须始终反映最新状态：
             用户答完追问后，旧卡若停在「还缺：出发地」，会与已生成的行程直接矛盾
             （测试报告 P2）。因此这里更新**最近一张**需求卡，而不是按轮追加。 */
          const lastSlots = [...messages.value].reverse().find(x => x.kind === 'slots')
          if (lastSlots) {
            lastSlots.slots = ev.data.slots
            lastSlots.missing = ev.data.missing
            lastSlots.assumed = ev.data.assumed ?? []
            api.saveMessage(lastSlots)
          } else {
            const m: ChatMessage = { ...base, id: api.newMessageId(), kind: 'slots', slots: ev.data.slots, missing: ev.data.missing, assumed: ev.data.assumed ?? [] }
            messages.value.push(m); turnMessages.push(m); api.saveMessage(m)
          }
          /* 出发地候选卡：只在确实缺出发地、且当前没有可交互的候选卡时补一张 */
          if (ev.data.missing.includes('origin')) {
            const pending = messages.value.some(x => x.kind === 'origin' && chat_originActive(x))
            if (!pending) {
              const om: ChatMessage = { ...base, id: api.newMessageId(), kind: 'origin' }
              messages.value.push(om); turnMessages.push(om); api.saveMessage(om)
            }
          }
          break
        }
        case 'ask': {
          /* 推荐卡复用 ask 事件（不新增事件名）：slot='recommend' 时渲染成推荐卡，
             其余 slot 仍是追问选项卡。两者会在一轮里同时出现，不能互相覆盖。 */
          if (ev.data.slot === 'recommend') {
            const rec: ChatMessage = {
              ...base, id: api.newMessageId(), kind: 'recommend',
              recommend: {
                scope: String(ev.data.scope ?? 'sights'),
                city: ev.data.city ?? null,
                items: ev.data.items ?? [],
                ...(ev.data.unavailable_reason ? { unavailable_reason: ev.data.unavailable_reason } : {})
              }
            }
            messages.value.push(rec); turnMessages.push(rec); api.saveMessage(rec)
            break
          }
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
          const m: ChatMessage = {
            ...base, id: api.newMessageId(), kind: 'plan',
            itinerary_id: ev.data.itinerary_id, plan: ev.data.plan,
            /* 住宿推荐随 plan 一起下发；只推荐、不下单，前端只做展示 */
            lodging: ev.data.lodging ?? null
          }
          messages.value.push(m); turnMessages.push(m); api.saveMessage(m)
          planMsg = m
          break
        }
        case 'explain_delta': {
          if (!explainMsg) {
            explainMsg = {
              ...base, id: api.newMessageId(), kind: 'explain', text: '', streaming: true,
              explainPurpose: ev.data.purpose ?? 'qa',
            }
            messages.value.push(explainMsg); turnMessages.push(explainMsg)
          }
          /* replace：用该片段整体替换已有内容（流式纠正/守卫重发），而非追加。 */
          explainMsg.text = ev.data.replace ? ev.data.text : (explainMsg.text ?? '') + ev.data.text
          break
        }
        case 'warning':
          warnings.push({ code: ev.data.code, message: ev.data.message, refs: ev.data.refs })
          break
        case 'locale':
          if (ev.data.action === 'forced_declared') warnings.push({ code: 'LOCALE_MISMATCH', message: '', refs: [] })
          else if (ev.data.action === 'auto_switch') {
            /* 用户整句在用另一门语言 → 界面跟着切。
               不切的话就是「我说中文、界面回越南语」，用户只会得出「它听不懂我」。
               后端已把会话语种切过去（同一 event 的 action=auto_switch），这里只同步 UI。 */
            const target = ev.data.detected as Locale
            const auth = useAuthStore()
            if (target && target !== auth.locale) {
              auth.set(target)
              ui.toastKey('chat.localeSwitched', 'text')
            }
          }
          break
        case 'done': {
          if (explainMsg) {
            explainMsg.streaming = false
            explainMsg.warnings = warnings
            api.saveMessage(explainMsg)
          }
          // 真实后端在追问轮也会发 warning（如 UNDERSTANDING_UNCERTAIN）：没有解释与行程消息时挂在最后一条上，不静默丢弃
          if (USE_HTTP && warnings.length && !explainMsg && !planMsg) {
            const last = turnMessages[turnMessages.length - 1]
            if (last) {
              last.warnings = warnings
              api.saveMessage(last)
            }
          }
          if (planMsg) {
            planMsg.warnings = warnings
            api.saveMessage(planMsg)
            const itin = planMsg.itinerary_id == null ? undefined : api.findItinerary(planMsg.itinerary_id)
            if (itin) {
              void saveSnapshot(itin)
              if (!timeline.value.some(n => n.type === 'plan_created' && n.message_id === planMsg!.id)) {
                addTimeline('plan_created', planMsg.id, `v1 · ${itin.title}`)
              }
              makeSegment(startId, planMsg.id)
            }
          }
          /* 固定澄清：对象不明确时后端直接给 key（零 LLM、零工具）。
             渲染成一条普通文本气泡，并把 clarificationKey 带上去，
             由 ChatWindow 用 $t() 显示对应文案。
             clarification_params：归一回显等场景需要带动态值（原话/归一结果）。 */
          if (ev.data.clarification && ev.data.clarification_key) {
            const cm: ChatMessage = {
              ...base, id: api.newMessageId(), kind: 'text',
              text: '', clarificationKey: ev.data.clarification_key,
              clarificationParams: (ev.data.clarification_params as Record<string, string> | undefined) ?? undefined
            }
            messages.value.push(cm); turnMessages.push(cm); api.saveMessage(cm)
          }
          if (ev.data.awaiting_user) {
            const last = turnMessages[turnMessages.length - 1]
            if (ev.data.await === 'origin' && last) awaiting.value = { kind: 'origin', messageId: last.id }
            else if (last?.kind === 'ask' && last.ask) awaiting.value = { kind: 'ask', messageId: last.id, slot: last.ask.slot, options: last.ask.options }
            else if (last?.kind === 'conflict' && last.conflict) awaiting.value = { kind: 'conflict', messageId: last.id, conflict: last.conflict }
            /* 问答轨等「插入式回答」：一轮里只有 explain_delta + done，没有新 ask 卡。
               此时保留上一轮的等待项，让追问卡继续可点（用户答完直接接回规划）。
               旧逻辑在此清空 awaiting，导致用户问一句「西街几点开门」后原追问卡变灰。 */
            // 保留原 awaiting（sendText 不清，这里也不清）
          } else {
            awaiting.value = null
          }
          break
        }
        case 'error':
          // 流内 error 事件：留一条可重试的错误消息，并按 code 走错误码中枢（登录引导 / 配额 / 通用提示）
          streamError.value = true
          const em: ChatMessage = { ...base, id: api.newMessageId(), kind: 'error', text: ev.data.code || 'INTERNAL' }
          messages.value.push(em); turnMessages.push(em); api.saveMessage(em)
          ui.handleApiError({ error: { code: ev.data.code, message: ev.data.message, request_id: '' } })
          break
      }
    }
  }

  function makeSegment(startId: number, endId: number) {
    const cid = conv.value!.id
    const seg = api.createSegment(cid, startId, endId)
    if (!seg) return
    segments.value.push(seg)
    addTimeline('segment_marker', endId, seg.marker)
  }

  function addTimeline(type: TimelineNode['type'], messageId: number, label: string) {
    const cid = conv.value!.id
    /* 去重范围：mock 查本地库（与原先一致）；真实后端没有同步可查的接口，查会话内已加载的节点 */
    const existing = USE_HTTP ? timeline.value : api.listTimeline(cid) as TimelineNode[]
    if (existing.some(n => n.conversation_id === cid && n.type === type && n.message_id === messageId && n.label === label)) return
    const node = api.addTimelineNode(cid, type, messageId, label)
    timeline.value.push(node)
  }

  function sendText(text: string) {
    if (!conv.value) return Promise.resolve(null)
    lastInput.value = { text }
    const optimistic = pushUser(text, 'text')
    return runStream(api.sendMessage(conv.value.id, { text }, optimistic.id), { optimistic, draft: text })
  }
  /* 结构化入口（首页五入口）：不发自然语言，直接带 action 走后端推荐分支。
     上屏的用户消息用入口分类名（来自 i18n key），让用户看到自己点了什么。 */
  function sendAction(action: { intent?: string; scope?: string; city?: string }, label = '') {
    if (!conv.value) return Promise.resolve(null)
    lastInput.value = { text: '', action }
    const optimistic = pushUser(label || action.scope || 'recommend', 'text')
    return runStream(api.sendMessage(conv.value.id, { text: '', action }, optimistic.id), { optimistic, draft: null })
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

  /* 分段改名 / 折叠：先改会话里的那份，再同步到存储（mock 本地库 / 真实后端 PATCH /segments/{id}） */
  function patchSegment(id: number, patch: { marker?: string; collapsed?: boolean }) {
    const local = segments.value.find(x => x.id === id)
    if (!local) return
    Object.assign(local, patch)
    void Promise.resolve(api.updateSegment(id, patch)).catch(e => useUiStore().handleApiError(e))
  }
  function renameSegment(id: number, marker: string) {
    patchSegment(id, { marker })
  }
  function toggleSegment(id: number) {
    const local = segments.value.find(x => x.id === id)
    if (local) patchSegment(id, { collapsed: !local.collapsed })
  }
  function isCollapsed(msgId: number): boolean {
    return segments.value.some(s => s.collapsed && msgId > s.start_message_id && msgId <= s.end_message_id)
  }

  /* 强制解除「流式中」锁。
     仅用于流已被判定死亡的兜底场景（连接半开导致 runStream 的 finally 不执行）：
     不复位就意味着用户此后每次发送都卡在 waitIdle 里，界面看起来完全没反应。 */
  function resetStreaming() {
    streaming.value = false
    currentState.value = ''
    streamError.value = true
  }

  return {
    conv, messages, segments, timeline, streaming, currentState, awaiting, streamError, planCount,
    open, sendText, sendAction, chooseOrigin, answerAsk, chooseConflict, retryLast, optionsVisible,
    renameSegment, toggleSegment, isCollapsed, addTimeline, loadSegmentsTimeline, resetStreaming
  }
})
