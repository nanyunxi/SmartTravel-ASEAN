#!/usr/bin/env node
/* 住宿推荐链路一致性检查（前端没有测试框架，用静态断言兜住契约）。
 *
 * 检查的链路：
 *   后端 fsm._lodging_recommendation → plan 事件附加字段 lodging
 *   → types.ts PlanEvent.data.lodging
 *   → stores/chat.ts 写入 ChatMessage.lodging
 *   → ChatWindow.vue 渲染（且**不含**价格/预订入口）
 *
 * 断链的后果是静默的：后端发了、前端不接，用户看不到住宿推荐，也不报错。
 */
const fs = require('fs')
const path = require('path')

const root = path.resolve(__dirname, '..')
const errors = []

function read(rel) {
  const p = path.join(root, rel)
  if (!fs.existsSync(p)) {
    errors.push(`缺少文件: ${rel}`)
    return ''
  }
  return fs.readFileSync(p, 'utf8')
}

const types = read('src/api/types.ts')
const chat = read('src/stores/chat.ts')
const view = read('src/components/ChatWindow.vue')

// 1. 类型契约：plan 事件要带 lodging
if (!/event:\s*'plan'[\s\S]{0,200}lodging\??:/.test(types)) {
  errors.push("types.ts: plan 事件缺少 lodging 字段")
}
// 2. ChatMessage 要能承载 lodging
if (!/interface ChatMessage[\s\S]{0,2000}lodging\??:\s*LodgingAdvice/.test(types)) {
  errors.push('types.ts: ChatMessage 缺少 lodging 字段')
}
// 3. store 要把事件里的 lodging 写进消息
if (!/ev\.data\.lodging/.test(chat)) {
  errors.push('stores/chat.ts: 没有把 plan 事件的 lodging 写入消息')
}
// 4. 视图要真的渲染
if (!/m\.lodging/.test(view)) {
  errors.push('ChatWindow.vue: 没有渲染 lodging')
}
// 5. 边界：只推荐、不下单——不允许出现价格/预订入口
const lodgingBlock = view.slice(view.indexOf('cw__lodging'), view.indexOf('cw__lodging') + 1600)
if (/¥|\bprice\b|bookUrl|booking_url|预订|立即预订/.test(lodgingBlock)) {
  errors.push('ChatWindow.vue: 住宿推荐区出现了价格或预订入口（应只推荐、不下单）')
}
// 6. 后端确实发了这个字段
const fsm = read('../server/app/agent/fsm.py')
if (!/plan_payload\["lodging"\]/.test(fsm)) {
  errors.push('fsm.py: plan 事件没有附加 lodging')
}

if (errors.length) {
  console.error('[check-lodging] FAIL')
  for (const e of errors) console.error('  -', e)
  process.exit(1)
}
console.log('OK: 住宿推荐链路一致（后端下发 → 类型 → store → 渲染，且不含价格/预订）')
