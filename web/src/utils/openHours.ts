/* 开放时间状态（信息层）：只解析可结构化的「HH:MM-HH:MM」模式，
   解析不了就返回 null（UI 显示「按景区公告」并置灰），绝不对自由文本硬解析出错误结论。 */

export interface OpenWindow { open: number; close: number }

/** 提取文本中的所有 HH:MM-HH:MM 时段；没有可结构化时段返回 null。
    支持「- / – / —」分隔，可含多个时段；对「全天」「免费」等自由文本不猜。 */
export function parseOpenWindows(text: string): OpenWindow[] | null {
  const t = (text ?? '').replace(/\s+/g, '')
  if (!t) return null
  const matches = [...t.matchAll(/(\d{1,2}):(\d{2})\s*[-–—]\s*(\d{1,2}):(\d{2})/g)]
  if (!matches.length) return null
  const windows: OpenWindow[] = []
  for (const m of matches) {
    const open = Number(m[1]) * 60 + Number(m[2])
    const close = Number(m[3]) * 60 + Number(m[4])
    if (Number(m[1]) > 23 || Number(m[3]) > 23 || Number(m[2]) > 59 || Number(m[4]) > 59) continue
    if (close > open) windows.push({ open, close })
    else if (close === 0 && open > 0) windows.push({ open, close: 1440 }) // 「08:00-00:00」按通宵处理
  }
  return windows.length ? windows : null
}

export type OpenState = 'open' | 'closed' | 'unknown'

export interface OpenStatus {
  state: OpenState
  /** i18n key：scenicDetail.openNow / openClosed / openByNotice */
  labelKey: string
}

export function openStatusOf(text: string, nowMin: number): OpenStatus {
  const windows = parseOpenWindows(text)
  if (!windows) return { state: 'unknown', labelKey: 'scenicDetail.openByNotice' }
  const open = windows.some(w => nowMin >= w.open && nowMin < w.close)
  return open
    ? { state: 'open', labelKey: 'scenicDetail.openNow' }
    : { state: 'closed', labelKey: 'scenicDetail.openClosed' }
}

/** 当前时间（分钟）；测试可注入 Date */
export function nowMinutes(d: Date = new Date()): number {
  return d.getHours() * 60 + d.getMinutes()
}

/** HH:MM（四语界面通用，数字不翻译） */
export function toHHMM(min: number): string {
  const m = ((min % 1440) + 1440) % 1440
  return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`
}
