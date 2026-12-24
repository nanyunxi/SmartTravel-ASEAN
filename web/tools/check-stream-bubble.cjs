/* 对话气泡统一 + 标题语义 + 流式替换语义的静态契约检查（零依赖，同 check-first-reply.cjs）。
 *
 * 用法：node tools/check-stream-bubble.cjs
 */
const fs = require('fs')
const path = require('path')

const root = path.resolve(__dirname, '..')
const read = (p) => fs.readFileSync(path.join(root, p), 'utf8')
let failed = 0
function check(name, cond, detail) {
  if (cond) console.log(`  ✓ ${name}`)
  else { failed++; console.log(`  ✗ ${name}${detail ? ' — ' + detail : ''}`) }
}

console.log('[1] 统一助手气泡外壳（AssistantBubble.vue）')
const ab = read('src/components/AssistantBubble.vue')
check('组件存在且声明 variant plain|titled|note', /variant\?:\s*'plain'\s*\|\s*'titled'\s*\|\s*'note'/.test(ab))
check('外壳 max-width 82%（与用户气泡一致）', /max-width:\s*82%/.test(ab))
check('外壳圆角 16 16 16 4', /border-radius:\s*16px 16px 16px 4px/.test(ab))
check('note 保留琥珀色语义', /\.ab--note\s*\{[\s\S]{0,200}?--amber-050/.test(ab))

const cw = read('src/components/ChatWindow.vue')
check('ChatWindow 引入 AssistantBubble', /import AssistantBubble from '\.\/AssistantBubble\.vue'/.test(cw))
check('纯文本走 AssistantBubble plain', /AssistantBubble[^>]*variant="plain"[^>]*:text="m\.text"/.test(cw) || /v-else-if="m\.role === 'assistant' && m\.kind === 'text'"[^>]*AssistantBubble/.test(cw) || /AssistantBubble v-else-if="m\.role === 'assistant' && m\.kind === 'text'"[^>]*variant="plain"/.test(cw))
check('explain 走 AssistantBubble（titled/plain 按 purpose）', /m\.explainPurpose === 'explain'\s*\?\s*'titled'\s*:\s*'plain'/.test(cw))
check('固定澄清走 AssistantBubble note', /AssistantBubble v-else-if="m\.clarificationKey" variant="note"/.test(cw))
check('已删除旧 .cw__say / .cw__explain 重复样式', !/\.cw__say\s*\{/.test(cw) && !/\.cw__explain\s*\{/.test(cw) && !/\.cw__explainhead/.test(cw))

console.log('[2] 标题语义：只有行程解释显示「行程说明」')
const chat = read('src/stores/chat.ts')
const http = read('src/api/http.ts')
const adapters = read('src/api/adapters.ts')
const types = read('src/api/types/chat.ts')
check('SSE 类型 explain_delta 带可选 purpose/replace', /explain_delta'; data: \{ text: string; purpose\?: 'qa' \| 'chat' \| 'explain'; replace\?: boolean \}/.test(types))
check('store 写入 explainPurpose（默认 qa）', /explainPurpose:\s*ev\.data\.purpose \?\? 'qa'/.test(chat))
check('store 支持 replace 替换语义', /ev\.data\.replace \? ev\.data\.text : \(explainMsg\.text \?\? ''\) \+ ev\.data\.text/.test(chat))
check('http.ts 透传 purpose', /purpose === 'explain' \|\| purpose === 'qa' \|\| purpose === 'chat'/.test(http))
check('http.ts 透传 replace', /data\.replace === true/.test(http))
check('adapters 还原 explain_purpose（无字段不传 → 不显示标题）', /explain_purpose/.test(adapters) && /explainPurpose:/.test(adapters))
check('mock 行程解释 explain_delta 带 purpose: explain', /purpose: 'explain'/.test(read('src/api/mock/stream.ts')))

console.log('[3] 后端 explain 事件带 purpose（行程解释）')
const fsm = read('../server/app/agent/fsm.py')
const disp = read('../server/app/agent/dispatcher.py')
const sse = read('../server/app/agent/sse_adapter.py')
check('fsm 行程解释 stream_explain purpose=explain', (fsm.match(/stream_explain\(rendered\["text"\], purpose="explain"\)/g) || []).length >= 2)
check('dispatcher 行程解释 purpose=explain', (disp.match(/stream_explain\(rendered\.get\("text", ""\), purpose="explain"\)/g) || []).length >= 2)
check('sse_adapter explain_delta_ev 支持可选 purpose', /def explain_delta_ev\(text: str, \*, purpose: str \| None = None\)/.test(sse))

console.log('[4] 11 种 SSE 事件契约不变')
const sseTs = read('src/api/sse.ts')
const EVENTS = ['state', 'slots', 'ask', 'locale', 'tool', 'plan', 'conflict', 'explain_delta', 'warning', 'done', 'error']
for (const e of EVENTS) {
  if (!sseTs.includes(`'${e}'`)) { failed++; console.log(`  ✗ 前端 sse.ts 缺少事件 ${e}`) }
}
check('前端 SSE_EVENTS 集合仍为 11 种', /const SSE_EVENTS = new Set\(\[[^\]]*\]\)/.test(sseTs))
check('后端 SSE_EVENTS 仍为 11 种', /SSE_EVENTS: frozenset\[str\] = frozenset\(\{[\s\S]*?\}\)/.test(sse))

console.log('[5] 伪流式节奏（Task 2）')
const es = read('../server/app/agent/explain_stream.py')
check('stream_explain 分片 + asyncio.sleep 节奏', /async for ev in stream_explain|async def stream_explain/.test(es) && /await asyncio\.sleep\(per_delay \/ 1000\.0\)/.test(es))
check('节奏参数来自配置（可关闭）', /explain_stream_min_ms/.test(es) && /explain_stream_max_ms/.test(es))
check('fsm._run_qa 用 stream_explain(purpose="qa")', /stream_explain\(full_text, purpose="qa"\)/.test(fsm))
check('fsm._run_travel_chat 用 stream_explain(purpose="chat")', /stream_explain\(answer, purpose="chat"\)/.test(fsm))
check('fsm._run_qa 通过 on_progress 转发进度', /on_progress=_on_progress/.test(fsm) && /progress_q/.test(fsm))
const qg = read('../server/app/agent/qa_graph.py')
check('qa_graph 工具循环发 state(RETRIEVE)/tool 进度', /on_progress/.test(qg) && /"state", \{"state": "RETRIEVE"\}/.test(qg))
check('dispatcher 答案用 stream_explain(purpose="qa")', /stream_explain\("".join\(body_parts\), purpose="qa"\)/.test(disp))

if (failed) { console.log(`\nFAILED: ${failed} 项不满足`); process.exit(1) }
console.log('\nOK: 助手气泡统一 / 标题语义 / 流式契约已就位')
