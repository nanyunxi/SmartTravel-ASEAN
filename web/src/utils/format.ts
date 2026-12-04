import type { Locale } from '@/api/types'

/* 日期按 locale 格式化；行程时刻统一 HH:MM（规格：数字不翻译） */
export function formatDate(iso: string, locale: Locale): string {
  try {
    const d = new Date(iso + 'T00:00:00')
    return new Intl.DateTimeFormat(locale, { month: 'short', day: 'numeric', weekday: 'short' }).format(d)
  } catch {
    return iso
  }
}