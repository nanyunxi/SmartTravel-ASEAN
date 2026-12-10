/* 阶段 1 一致性检查：刷新恢复路径必须与实时流产生同样的 origin 候选卡。
 *
 * 为什么用脚本而不是单测：前端当前**没有测试框架**（package.json 无 vitest/jest，
 * src 下 0 个 .spec/.test 文件）。为一条断言引入整套测试基建属于「顺手重构」，
 * 与提示词的硬约束冲突。这里用 node 直接跑，零新依赖。
 *
 * 检查两件事：
 * 1. adapters.ts 的 messagesFromWire 在 missing 含 origin 时会补出 kind==='origin'
 * 2. 实时流路径（chat.ts 的 case 'slots'）用的是同一个判据 missing.includes('origin')
 *
 * 用法：node tools/check-origin-card.cjs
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

console.log('[1] 刷新恢复路径（adapters.ts messagesFromWire）')
const adapters = read('src/api/adapters.ts')
check(
  'missing 含 origin 时补出 kind=origin 消息',
  /if\s*\(\s*arr\(c\.missing\)\.map\(String\)\.includes\('origin'\)\s*\)\s*push\(\{\s*role:\s*'assistant',\s*kind:\s*'origin'/.test(
    adapters.replace(/\s+/g, ' ')
  ),
  '未找到 origin 补卡逻辑'
)
check(
  'slots 消息保留 missing 字段',
  /kind:\s*'slots'[\s\S]{0,160}?missing:\s*arr\(c\.missing\)/.test(adapters),
  'slots 消息未保留 missing'
)

console.log('[2] 实时流路径（stores/chat.ts case "slots"）')
const chat = read('src/stores/chat.ts')
check(
  '实时流按 missing.includes("origin") 补卡',
  /if\s*\(\s*ev\.data\.missing\.includes\('origin'\)\s*\)/.test(chat),
  '实时流未按 missing 判断'
)
check(
  '实时流与刷新恢复使用同一判据',
  /missing\.includes\('origin'\)/.test(chat) && /missing.*includes\('origin'\)/.test(adapters),
  '两条路径判据不一致'
)

console.log('[3] 需求确认卡不会被 missing 非空的 slots 触发（不构成 UI 打断）')
const chatWindow = read('src/components/ChatWindow.vue')
check(
  'SlotCard 渲染条件要求 missing 为空',
  /m\.kind\s*===\s*'slots'\s*&&\s*m\.slots\s*&&\s*\(m\.missing\s*\?\?\s*\[\]\)\.length\s*===\s*0/.test(
    chatWindow.replace(/\s+/g, ' ')
  ),
  'SlotCard 未限定 missing 为空'
)
check(
  'OriginPicker 渲染条件为 kind===origin',
  /m\.kind\s*===\s*'origin'/.test(chatWindow),
  'OriginPicker 渲染条件缺失'
)

console.log('[4] 出发地已改为直接问：后端不再发 slots，前端候选卡不会触发')
/* 用户反馈「为什么还是这么多景点让用户选择？直接去掉」——
   出发地候选卡会列全库最多 200 条 POI。后端 `_ask_or_wait` 已改为只发 ask 问句、
   不再发 slots 事件；前端建卡条件是 slots.missing 含 origin，因此自然不触发。
   这条检查盯住"别再把候选卡的数据源塞回来"。 */
const fsmSrc = read('../server/app/agent/fsm.py')
const askOrWait = fsmSrc.slice(
  fsmSrc.indexOf('async def _ask_or_wait'),
  fsmSrc.indexOf('async def ', fsmSrc.indexOf('async def _ask_or_wait') + 10)
)
const askCode = askOrWait
  .split('\n')
  .filter((ln) => ln.trim() && !ln.trim().startsWith('#'))
  .join('\n')
check(
  '追问流程不再发 slots 事件（候选卡数据源已移除）',
  !askCode.includes('self._ev("slots"'),
  '_ask_or_wait 仍在发 slots，出发地候选卡会被重新触发'
)

console.log('[4] 后端落库时保留 missing（刷新恢复的数据来源）')
const serverChat = read('../server/app/services/chat.py')
check(
  'assistant_content 写入 missing',
  /assistant_content\["missing"\]\s*=\s*data\.get\("missing"\)/.test(serverChat),
  'missing 未落库，刷新后会丢候选卡'
)

console.log('')
if (failed) {
  console.log(`FAIL: ${failed} 项不一致`)
  process.exit(1)
}
console.log('OK: 实时流与刷新恢复路径一致，origin 候选卡可正常渲染')
