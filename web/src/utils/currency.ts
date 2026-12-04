import type { Locale } from '@/api/types'

/* 价格就地换算（信息层，仅展示）：给非中文用户一个票价 / 预算的量级参考。
   硬规则：
   - 不参与求解、预算判定或任何业务计算，只做展示；
   - zh-CN 不换算；vi-VN → VND，th-TH → THB，en → USD；
   - 汇率为静态快照（来源按「中国外汇交易中心公布人民币汇率中间价」口径标注），
     上线前需定期刷新；展示必须带「仅供参考 · 汇率 <capturedAt>」；
   - 数字不参与翻译，取整到有意义位数（VND 千位、THB 个位、USD 小额保留 1 位小数）。 */

export type FxCurrency = 'VND' | 'THB' | 'USD'

export interface FxEntry {
  currency: FxCurrency
  /** 1 CNY 兑目标币（中间价近似静态快照） */
  rate: number
  capturedAt: string
}

/* 快照日期 2026-11-30；若刷新汇率，同步更新 capturedAt */
export const FX_TABLE: Record<'zh-CN' | 'en' | 'vi-VN' | 'th-TH', FxEntry | null> = {
  'zh-CN': null, // 中文界面不换算
  'vi-VN': { currency: 'VND', rate: 3580, capturedAt: '2026-11-30' },
  'th-TH': { currency: 'THB', rate: 4.85, capturedAt: '2026-11-30' },
  en: { currency: 'USD', rate: 0.14, capturedAt: '2026-11-30' }
}

const numFmt = new Intl.NumberFormat('en-US')

function roundTo(v: number, currency: FxCurrency): number {
  if (currency === 'VND') return Math.round(v / 1000) * 1000
  if (currency === 'THB') return Math.round(v)
  return v < 20 ? Math.round(v * 10) / 10 : Math.round(v)
}

export interface FxDisplay {
  /** 形如「≈ 790,000 VND」；货币符号不翻译 */
  text: string
  capturedAt: string
  currency: FxCurrency
}

/** 人民币金额 → 当前界面语言的目标币展示；zh-CN / 无数据 / 非正数返回 null */
export function fxFromCny(cny: number, locale: Locale): FxDisplay | null {
  const fx = FX_TABLE[locale]
  if (!fx || !Number.isFinite(cny) || cny <= 0) return null
  return { text: `≈ ${numFmt.format(roundTo(cny * fx.rate, fx.currency))} ${fx.currency}`, capturedAt: fx.capturedAt, currency: fx.currency }
}

/** 从票价自由文本里提取首个金额（元）：无数字或「免费」类文案返回 null，不对自由文本硬解析 */
export function firstPriceCny(text: string): number | null {
  const t = (text ?? '').trim()
  if (!t || /免费|免票|free/i.test(t)) return null
  const m = t.match(/\d+(?:\.\d+)?/)
  if (!m) return null
  const v = Number(m[0])
  return Number.isFinite(v) && v > 0 ? v : null
}
