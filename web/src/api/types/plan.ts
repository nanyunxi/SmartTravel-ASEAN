/**
 * 行程结构：站点、每天、整份计划、校验报告与裁决。
 *
 * 2026-12-20 从 `api/types.ts` 按领域拆分；对外仍通过 `@/api/types` 导入。
 */

import type { PoiCategory } from './catalog'
import type { Citation, TravelMode } from './core'

export interface TravelLeg {
  mode: TravelMode
  minutes: number
  from: string
  from_zh: string
  to_zh: string
  estimated: boolean
  distance_m?: number
  note?: string
}

export type ConstraintGrade = 'hard' | 'reference' | 'blocked'

export interface Stop {
  seq: number
  poi_id: number
  name_zh: string
  name_vi: string
  name_en: string
  name_th: string
  address_zh: string
  category: PoiCategory
  arrive: string
  leave: string
  stay_minutes: number
  walk_minutes: number
  travel: TravelLeg | null
  ticket_cny: number
  ticket_note: string | null
  ticket_known: boolean
  citations: Citation[]
  warnings: string[]
  locked: boolean
}

/* 每日出发地 / 住宿点（新增字段，非求解产物）：只存在于本地行程数据里，
   服务「今天从哪儿出门」的展示与出行顺序；同一天内唯一，多日行程可每天一个。
   kind='stay' 表示这一天从住宿点（家 / 酒店）出发，卡片上只标「住宿」，不含价格、房型与任何预订入口。 */

export type DayOriginKind = 'origin' | 'stay'

export interface DayOrigin {
  name: string
  address: string
  kind: DayOriginKind
  located: boolean
  lat?: number
  lng?: number
  poi_id?: number
}

export interface DayPlan {
  day_index: number
  date: string
  start_time: string
  end_time: string
  walk_minutes: number
  cost_cny: number
  cost_note: string | null
  stops: Stop[]
  /* 新增可选字段：当天出发地；缺省即「未设置出发地」 */
  origin?: DayOrigin | null
  /* C2：天级锁定。锁定天在重排（对话改点 / 局部重排）时整体不动，
     对它的 add/remove/swap 请求返回业务错误 LOCKED_DAY_CONFLICT。 */
  locked_day?: boolean
}

/* 重排变更（C2 契约增补）：
   - add_poi / remove_poi / lock / unlock：poi_id 必填，day_index 可选（默认第 1 天）；
     add_poi 还可带 slot（morning/noon/evening）：用户指定的「上午/中午/晚上」时段偏好，
     服务端据此把新增点位的到达窗口收紧到该时段；时段放不下返回业务错误 SLOT_NO_FIT。
   - lock_day / unlock_day：仅 day_index；
   - swap_poi：poi_id（被换下的点）+ replacement_poi_id（换上的点）+ day_index。
   全部走 POST /itineraries/{id}/replan，仍强制 Idempotency-Key。 */

export interface Plan {
  days: DayPlan[]
  /* 新增可选字段：「移出当天」的点位暂存于此，不进入任何一天的日程 */
  unplanned?: Stop[]
  /* C1 降级标记：候选景点不足以排满用户请求的天数时，
     后端只输出排得满的天（days_filled），并记录用户原请求（days_requested）。
     前端据此给出「景点不足」的解释，而不是让用户对着空天疑惑。 */
  days_requested?: number
  days_filled?: number
}

export interface SolverStats {
  feasible: boolean
  optimal: boolean
  solve_ms: number
  dropped: string[]
  relaxations: string[]
}

/* 校验裁决（后端 validator/verdict.py 产出，设计文档 §5.5）。
   status 三态：pass 全部通过 / repaired 自动修复后通过 / degraded 仍有硬失败。

   **degraded 时前端必须展示 issues**——不得只显示结论（§4.1 不变量 6）。 */
export interface VerdictIssue {
  ruleId: string
  level: 'hard' | 'soft'
  target: string
  message: string
  fixHint?: string
}

export interface VerdictRepair {
  attempt: number
  ruleId: string
  action: string
  target: string
  before: string
  after: string
}

export interface Verdict {
  status: 'pass' | 'repaired' | 'degraded'
  issues: VerdictIssue[]
  repairs: VerdictRepair[]
  checkedAt?: string
}

export interface ValidatorReport {
  passed: boolean
  verified: boolean
  errors: { code: string; message: string }[]
  warnings: { code: string; refs: string[] }[]
  unverified_segments: { from: string; to: string; reason: string }[]
  reference_based_stops: number[]
  /* 站点总数（后端校验器新增）。0 = 空行程：没有任何"时段"可校验，必须判 failed。
     缺省（老数据）时按原口径处理，不猜。 */
  stop_count?: number
  /* 裁决（可定位条目 + 修复记录）。老数据无此字段，按缺省处理。 */
  verdict?: Verdict
}
