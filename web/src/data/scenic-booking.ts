/* 景区「需提前预约 / 购票」覆盖表（信息层，不做交易）：
   只收录有可靠出处的景点（官方运营方口径或 A 级已抓取来源，出处见 docs/data/阳朔点位资料_溯源记录.md）；
   没有数据的景点一律不显示预约卡，不虚构渠道名。
   key 为 scenic/data 的 scenicId（见 scenic/index.ts getScenicId）。
   渠道与说明为内容层中文（出处原文恒为中文），UI 标签走 i18n。 */

export interface ScenicBooking {
  required: boolean
  channel: string
  note?: string
  source: { name: string; capturedAt: string }
}

export const scenicBooking: Record<string, ScenicBooking> = {
  /* 遇龙河景区（台账名「诗画遇龙景区」，4A，阳朔县）：官网《预约筏工》页 A 级已抓取（2026-11-17）。
     原文依据：「景区各码头竹筏票可提前3-7天在线上进行实名制预订」；官方小程序名「遇龙河景区」见于溯源记录复核清单。 */
  'guilin-yangshuo-0cs6pb6': {
    required: true,
    channel: '遇龙河景区官方渠道：微信小程序「遇龙河景区」／官网 ysylh.cn《预约筏工》页',
    note: '各码头竹筏票可提前 3-7 天在线实名预订；服务热线 0773-6777388',
    source: { name: '遇龙河景区官网《预约筏工》页（运营方口径）', capturedAt: '2026-11-17' }
  },
  /* 世外桃源旅游区（4A，阳朔县白沙镇）：桂林中旅票价页 A 级已抓取（2026-11-17）。
     原文依据：「提前2小时预定」「凭短信验证码验票入园」。 */
  'guilin-yangshuo-1sx6lra': {
    required: true,
    channel: '线上授权售票渠道（含授权旅行社），入园凭短信验证码换票',
    note: '建议提前 2 小时预订，凭短信验证码验票入园',
    source: { name: '桂林中旅网站世外桃源票价页（预订口径）', capturedAt: '2026-11-17' }
  }
}

export function getScenicBooking(scenicId: string): ScenicBooking | null {
  return scenicBooking[scenicId] ?? null
}
