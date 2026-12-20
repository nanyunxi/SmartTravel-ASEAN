/**
 * API 类型统一出口。
 *
 * 2026-12-20：`api/types.ts` 拆成 `types/` 目录（按领域），
 * 本文件 re-export 全部名字，`from '@/api/types'` 全部照旧可用。
 *
 * 模块地图：
 * - `core`      基础类型（语种/用户/槽位/引用）
 * - `plan`      行程结构与校验
 * - `itinerary` 行程实体与变更
 * - `catalog`   台账数据
 * - `chat`      对话与 SSE
 */
export * from './core'
export * from './plan'
export * from './catalog'
export * from './itinerary'
export * from './chat'
