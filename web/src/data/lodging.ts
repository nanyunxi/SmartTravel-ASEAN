/* 住宿区域建议（信息层，B4）：
   - 只做「区域级」建议：适合人群 / 价位段 / 交通特点，不出现具体酒店名、价格与任何预订入口；
   - 内容层中文（同出处口径），UI 标签走 i18n（lodging.*）；
   - 来源为区域级公开旅游信息的整理，标注抓取日期；不是广告，也不构成预订服务。 */

export type LodgingCityKey = 'guilin' | 'yangshuo'

export interface LodgingArea {
  cityKey: LodgingCityKey
  area: string
  fit: string
  price: string
  transport: string
  source: { name: string; capturedAt: string }
}

export const lodgingAreas: LodgingArea[] = [
  {
    cityKey: 'guilin',
    area: '象山区 · 两江四湖 / 象山周边',
    fit: '首次到访、亲子与带老人家庭',
    price: '中档为主，江景/湖景房偏高',
    transport: '步行可达两江四湖步道与象山景区；往桂林站约 10–20 分钟车程，往桂林北站约 30–40 分钟',
    source: { name: '公开旅游信息整理（区域级建议，不含具体酒店）', capturedAt: '2026-11-30' }
  },
  {
    cityKey: 'guilin',
    area: '秀峰区 · 十字街—东西巷一带',
    fit: '想吃城区小吃与夜市、喜欢热闹的游客',
    price: '经济型到中档密集',
    transport: '步行生活圈，公交与打车方便，漓江边步行即到',
    source: { name: '公开旅游信息整理（区域级建议，不含具体酒店）', capturedAt: '2026-11-30' }
  },
  {
    cityKey: 'guilin',
    area: '七星区 · 漓江东岸（七星公园周边）',
    fit: '偏好安静、自驾与商旅客人',
    price: '中档偏上',
    transport: '与市中心一桥之隔，自驾停车相对容易',
    source: { name: '公开旅游信息整理（区域级建议，不含具体酒店）', capturedAt: '2026-11-30' }
  },
  {
    cityKey: 'yangshuo',
    area: '西街周边',
    fit: '夜生活与美食优先、独自或朋友结伴',
    price: '全档密集，旺季价格上浮明显',
    transport: '步行核心区；旺季部分路段限行，行李多建议车停外围步行进入',
    source: { name: '公开旅游信息整理（区域级建议，不含具体酒店）', capturedAt: '2026-11-30' }
  },
  {
    cityKey: 'yangshuo',
    area: '十里画廊 / 工农桥一带',
    fit: '度假慢节奏、骑行爱好者',
    price: '中档与民宿为主',
    transport: '离西街约 10–20 分钟车程，适合骑行电动车；餐饮选择少于西街',
    source: { name: '公开旅游信息整理（区域级建议，不含具体酒店）', capturedAt: '2026-11-30' }
  },
  {
    cityKey: 'yangshuo',
    area: '遇龙河沿岸（旧县—骥马一带）',
    fit: '山水度假、蜜月与摄影',
    price: '中高端民宿为主',
    transport: '离县城约 15–30 分钟车程，公共交通少，建议自驾或包车',
    source: { name: '公开旅游信息整理（区域级建议，不含具体酒店）', capturedAt: '2026-11-30' }
  }
]

export function lodgingFor(cityKey: string | null | undefined): LodgingArea[] {
  return cityKey ? lodgingAreas.filter(a => a.cityKey === cityKey) : []
}
