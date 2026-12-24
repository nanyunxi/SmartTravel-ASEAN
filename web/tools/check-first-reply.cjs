/* 首条回复「必须刷新才出来」的回归守卫（用户实测问题 1）。
 *
 * 为什么用脚本而不是组件测试：前端当前**没有测试框架**（package.json 无
 * vitest/jest，src 下 0 个 .spec/.test 文件）。为一条断言引入整套测试基建
 * 属于「顺手重构 + 新增依赖」，与提示词硬约束冲突。这里用 node 直接扫源码，
 * 零新依赖，与 tools/check-origin-card.cjs 同一套做法。
 *
 * 检查的是**竞态的构造条件**，不是行为本身：
 * 1. 路由归一/重载时不能覆盖乐观上屏的消息（chat.open 的 merge）
 * 2. 流式中不能被重新加载（ChatView 的 streaming 守卫）
 * 3. 首页待发送输入只能消费一次（pendingConsumed 锁，且不再依赖 messages 为空）
 * 4. 首字节必须有可见反馈（runStream 先 push 占位气泡，ChatWindow 渲染它）
 *
 * 用法：node tools/check-first-reply.cjs
 */
const fs = require('fs')
const path = require('path')

const root = path.resolve(__dirname, '..')
const read = (p) => fs.readFileSync(path.join(root, p), 'utf8')

let failed = 0
function check(name, cond, detail) {
  if (cond) {
    console.log(`  ✓ ${name}`)
  } else {
    failed++
    console.log(`  ✗ ${name}${detail ? ' — ' + detail : ''}`)
  }
}

console.log('[1] 乐观上屏消息不被会话重载覆盖（stores/chat.ts open）')
const chat = read('src/stores/chat.ts')
check(
  'pushUser 标记 optimistic',
  /optimistic:\s*true/.test(chat),
  'pushUser 未标记乐观消息'
)
check(
  'open() 保留乐观消息（按 conversation_id 过滤后追加）',
  /filter\(m => m\.optimistic && m\.conversation_id === opened\.id\)/.test(chat),
  'open() 仍直接 messages.value = msgs'
)
check(
  'open() 不把已落库的同文本消息再追加一遍',
  /msgs\.slice\(-8\)/.test(chat) && /tail\.some\(x => x\.role === m\.role && x\.text === m\.text\)/.test(chat),
  '缺少同文本去重'
)

console.log('[2] 流式中不重新加载会话（views/ChatView.vue）')
const view = read('src/views/ChatView.vue')
check(
  'openConv 有 streaming 短路',
  /if \(chat\.streaming && convId != null && chat\.conv\?\.id === convId\) return/.test(view),
  'openConv 未对流式中的同会话短路'
)
check(
  'watch 不再重复 open 同一会话',
  /watch\(\(\) => route\.params\.id[\s\S]{0,200}?if \(chat\.streaming\) return[\s\S]{0,80}?openConv\(\)/.test(view),
  'watch 缺少 streaming 守卫'
)

console.log('[3] 首页待发送输入只消费一次（consumePendingInput）')
check(
  '存在 pendingConsumed 一次性锁',
  /let pendingConsumed = false/.test(view) && /if \(pendingConsumed\) return/.test(view),
  '缺少 pendingConsumed 锁'
)
check(
  '不再以「messages 为空」为发送条件',
  !/pending && chat\.conv && !chat\.messages\.length/.test(view),
  '仍在使用脆弱的 !chat.messages.length 判据'
)
check(
  '发送前等待流结束',
  /await waitIdle\(\)/.test(view),
  '未在发送前等待 idle'
)

console.log('[4] 首字节可见反馈（stores/chat.ts runStream + ChatWindow.vue）')
check(
  'runStream 先 push 空流式占位',
  /kind: 'text', text: '', streaming: true/.test(chat),
  '没有占位气泡'
)
check(
  '收到实质事件后撤掉占位',
  /dropPlaceholder\(\)/.test(chat) && /if \(received > 0\)/.test(chat),
  '占位没有回收路径'
)
const cw = read('src/components/ChatWindow.vue')
/* 2026-12-22：助手文本气泡统一到 AssistantBubble.vue 外壳，占位文案在组件内。
   占位分支与「正在理解」文案需一起在位（一个在 ChatWindow 条件里，一个在组件里）。 */
const ab = read('src/components/AssistantBubble.vue')
check(
  'ChatWindow 渲染「正在理解」占位',
  /m\.kind === 'text' && m\.streaming && !m\.text/.test(cw) && /thinking/.test(cw) && /\$t\('chat\.thinking'\)/.test(ab),
  '占位没有渲染分支'
)

console.log('[5] 流结束后同步会话缓存（标题/槽位不至于过期）')
check(
  'currentConversation 为空时补拉一次',
  /else if \(USE_HTTP\)[\s\S]{0,400}?api\.getConversation\(cid\)/.test(chat),
  'finally 里没有补拉'
)

if (failed) {
  console.log(`\nFAILED: ${failed} 项不满足`)
  process.exit(1)
}
console.log('\nOK: 首条回复的竞态保护与首字节反馈已就位')
