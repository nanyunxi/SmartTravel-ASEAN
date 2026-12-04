/* 紧急与服务信息（信息层，静态数据）：
   - 电话为官方公开求助号码，不涉及任何代拨/交易；
   - 免签政策为「摘要 + 更新日期 + 以官方最新公告为准」的非承诺式表述；
   - 内容文案在语言包 services.*（zh/en/vi 全量，th 按既有策略回退 en，界面横幅已提示）；
   - 就近医院提示留待后端接入，本页不做。 */

export interface ServiceEntry {
  id: string
  /** tel: 拨号链接（紧急电话）；空则纯文本条目 */
  tel?: string
  /** i18n key：services.entries.<id> */
  labelKey: string
}

export interface ServiceGroup {
  id: 'emergency' | 'visa' | 'payment'
  icon: string
  /** i18n key：services.groups.<id> */
  titleKey: string
  /** i18n key：services.notes.<id>（组说明，可省略） */
  noteKey?: string
  /** 出处恒为中文（口径同 citation） */
  source: { name: string; capturedAt: string }
  entries: ServiceEntry[]
}

export const serviceGroups: ServiceGroup[] = [
  {
    id: 'emergency',
    icon: 'flag',
    titleKey: 'services.groups.emergency',
    noteKey: 'services.notes.emergency',
    source: { name: '公安部报警/火警/急救电话与外交部全球领事保护热线（官方公开号码）', capturedAt: '2026-11-30' },
    entries: [
      { id: 'p110', tel: '110', labelKey: 'services.entries.p110' },
      { id: 'p119', tel: '119', labelKey: 'services.entries.p119' },
      { id: 'p120', tel: '120', labelKey: 'services.entries.p120' },
      { id: 'p12301', tel: '12301', labelKey: 'services.entries.p12301' },
      { id: 'p12308', tel: '+86-10-12308', labelKey: 'services.entries.p12308' }
    ]
  },
  {
    id: 'visa',
    icon: 'globe',
    titleKey: 'services.groups.visa',
    noteKey: 'services.notes.visa',
    source: { name: '中国国家移民管理局与外交部公告口径（政策摘要，非承诺式表述）', capturedAt: '2026-11-30' },
    entries: [
      { id: 'visa_sg', labelKey: 'services.entries.visa_sg' },
      { id: 'visa_th', labelKey: 'services.entries.visa_th' },
      { id: 'visa_my', labelKey: 'services.entries.visa_my' },
      { id: 'visa_bn', labelKey: 'services.entries.visa_bn' },
      { id: 'visa_other', labelKey: 'services.entries.visa_other' }
    ]
  },
  {
    id: 'payment',
    icon: 'ticket',
    titleKey: 'services.groups.payment',
    source: { name: '支付宝/微信支付官方帮助中心要点与运营商公开信息（摘要）', capturedAt: '2026-11-30' },
    entries: [
      { id: 'pay_alipay', labelKey: 'services.entries.pay_alipay' },
      { id: 'pay_wechat', labelKey: 'services.entries.pay_wechat' },
      { id: 'pay_esim', labelKey: 'services.entries.pay_esim' }
    ]
  }
]
