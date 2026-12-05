/* text/event-stream 增量解析（设计文档 §7.4）。
   只负责把字节流切成帧并解析 event / data / id，不解释事件含义——
   事件分发按 event 字段走，不解析 data 文本判断阶段。 */

export interface SseFrame {
  event: string
  /* 多行 data 按 SSE 规范以 \n 连接 */
  data: string
  /* 帧内 id: 行；服务端补发（Last-Event-ID 重连）的事件不带 id */
  id?: string
}

export function createSseParser() {
  let buffer = ''
  let event = ''
  let dataLines: string[] = []
  let id: string | undefined

  function take(): SseFrame | null {
    const hasData = dataLines.length > 0
    const frame: SseFrame | null = hasData ? { event: event || 'message', data: dataLines.join('\n'), id } : null
    event = ''
    dataLines = []
    id = undefined
    return frame
  }

  function line(raw: string): SseFrame | null {
    if (raw === '') return take()
    if (raw.startsWith(':')) return null // 注释 / 心跳行
    const colon = raw.indexOf(':')
    const field = colon < 0 ? raw : raw.slice(0, colon)
    // 冒号后仅去掉一个空格；其余空格属于值
    let value = colon < 0 ? '' : raw.slice(colon + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'event') event = value
    else if (field === 'data') dataLines.push(value)
    else if (field === 'id' && !value.includes('\u0000')) id = value
    // retry 与未知字段忽略
    return null
  }

  return {
    /* 喂入一段已解码文本，返回其中已完整的帧（兼容 LF / CRLF / 跨 chunk 的 \r\n） */
    push(chunk: string): SseFrame[] {
      buffer += chunk
      const out: SseFrame[] = []
      let nl = buffer.indexOf('\n')
      while (nl >= 0) {
        const raw = buffer.slice(0, nl)
        buffer = buffer.slice(nl + 1)
        const frame = line(raw.endsWith('\r') ? raw.slice(0, -1) : raw)
        if (frame) out.push(frame)
        nl = buffer.indexOf('\n')
      }
      return out
    },
    /* 流结束：把没有空行收尾的最后一帧吐出来 */
    flush(): SseFrame[] {
      const rest = buffer
      buffer = ''
      const frames: SseFrame[] = []
      const raw = rest.endsWith('\r') ? rest.slice(0, -1) : rest
      const frame = raw === '' ? null : line(raw)
      if (frame) frames.push(frame)
      const last = take()
      if (last) frames.push(last)
      return frames
    }
  }
}

const SSE_EVENTS = new Set(['state', 'slots', 'ask', 'locale', 'tool', 'plan', 'conflict', 'explain_delta', 'warning', 'done', 'error'])

/* 固定 11 种事件；不在契约内或 data 非合法 JSON 的帧返回 null（由调用方跳过） */
export function sseEventOf(frame: SseFrame): { event: string; data: Record<string, unknown> } | null {
  if (!SSE_EVENTS.has(frame.event)) return null
  try {
    const data = JSON.parse(frame.data)
    if (!data || typeof data !== 'object' || Array.isArray(data)) return null
    return { event: frame.event, data: data as Record<string, unknown> }
  } catch {
    return null
  }
}
