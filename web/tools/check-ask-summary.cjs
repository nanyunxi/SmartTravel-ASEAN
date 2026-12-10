#!/usr/bin/env node
/* 「已了解」摘要链路一致性检查。
 *
 * 用户报告：「总是需要刷新才会出『已了解』卡片」。
 * 根因：Vite HMR 没有热更 `adapters.ts`（它只热更了 .vue 文件），
 * 浏览器里跑的还是旧的 normalizeAsk（不透传 summary）。
 * 刷新页面会重新请求所有模块，所以刷新后就正常了。
 *
 * 这不是代码 bug，而是**开发期 HMR 盲区**：改 .ts 里的纯函数时，
 * 只有被 .vue 直接 import 的那一层会更新，中间层可能被缓存。
 *
 * 这条检查的价值：把「链路每一环都在」变成可验证的断言，
 * 任何人改动其中一环而忘了另一环，跑一下就知道。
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
const adapters = read('src/api/adapters.ts')
const chat = read('src/stores/chat.ts')
const askCard = read('src/components/AskCard.vue')
const chatWindow = read('src/components/ChatWindow.vue')

// 1. 类型：AskSummary 存在，且 ChatMessage.ask 与 SseEvent.ask 都带 summary
if (!/export interface AskSummary/.test(types)) {
  errors.push('types.ts: 缺 AskSummary 类型')
}
if (!/ask\?:\s*\{[\s\S]{0,400}?summary\?:\s*AskSummary/.test(types)) {
  errors.push('types.ts: ChatMessage.ask 缺 summary 字段')
}
if (!/event:\s*'ask'[\s\S]{0,400}?summary\?:\s*AskSummary/.test(types)) {
  errors.push('types.ts: SseEvent 的 ask 分支缺 summary 字段')
}

// 2. 适配层：normalizeAsk 必须透传 summary
if (!/out\.summary\s*=\s*a\.summary/.test(adapters)) {
  errors.push('adapters.ts: normalizeAsk 未透传 summary（流式路径会丢字段）')
}

// 3. store：ask 事件原样保留（不能手写字段白名单）
if (!/kind:\s*'ask',\s*ask:\s*ev\.data/.test(chat)) {
  errors.push('stores/chat.ts: ask 事件未原样透传（可能裁掉了 summary）')
}

// 4. 组件：AskCard 接收并渲染 summary
if (!/summary\?:\s*AskSummary/.test(askCard)) {
  errors.push('AskCard.vue: props 缺 summary')
}
if (!/summaryLine/.test(askCard)) {
  errors.push('AskCard.vue: 未计算 summaryLine')
}

// 5. 父组件：必须把 summary 传下去
if (!/:summary="m\.ask\.summary"/.test(chatWindow)) {
  errors.push('ChatWindow.vue: 未把 summary 传给 AskCard')
}

if (errors.length) {
  console.error('[check-ask-summary] FAIL')
  for (const e of errors) console.error('  -', e)
  process.exit(1)
}
console.log('OK: 「已了解」摘要链路完整（类型 → 适配 → store → 组件 → 父组件）')
