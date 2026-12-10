/* 槽位完整性端到端验证：用 Vite SSR 加载真实前端模块（含 mock 流），不依赖浏览器。
 *
 * 验证四件事：
 * 1. 多轮增量：第一轮给天数/同行人，第二轮只说「预算改成 500」，天数与同行人不能丢；
 * 2. 必问不设上限：缺关键信息时第 3 轮仍追问，且不出 plan；
 * 3. 默认值必须标注：非必填项缺失时 slots 事件带 assumed；
 * 4. origin 禁止默认值。
 *
 * 运行：node verify-slot-completeness.mjs
 */
import { createServer } from 'vite'

/* mock 层用到 localStorage（种子库/游客上下文），Node 下补一个内存实现 */
const store = new Map()
globalThis.localStorage = {
  getItem: k => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: k => store.delete(k),
  clear: () => store.clear(),
  key: i => [...store.keys()][i] ?? null,
  get length() { return store.size }
}
globalThis.performance = globalThis.performance ?? { now: () => Date.now() }

const server = await createServer({
  server: { middlewareMode: true },
  appType: 'custom',
  logLevel: 'error'
})

let failed = 0
const check = (name, ok, detail) => {
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${ok ? '' : '  → ' + detail}`)
}

try {
  const { agentStream } = await server.ssrLoadModule('/src/api/mock/stream.ts')
  const { defaultSlots, poiById } = await server.ssrLoadModule('/src/api/mock/engine.ts')

  const newConv = () => ({
    id: 1, user_id: 1, guest_id: null, title: 't', status: 'active',
    last_active_at: '', slots: { ...defaultSlots('zh-CN') }, ask_round: 0
  })

  const run = async (conv, input) => {
    const events = []
    for await (const ev of agentStream(conv, input, {})) events.push(ev)
    return events
  }

  const setOrigin = conv => {
    const p = poiById(13)
    conv.slots.origin = { name: p.name_zh, name_zh: p.name_zh, lat: p.lat, lng: p.lng, poi_id: 13 }
  }

  /* 用例 1：多轮增量合并 */
  {
    const conv = newConv()
    await run(conv, { text: '两个人两天从阳朔县城出发' })
    const days = conv.slots.days
    const adults = conv.slots.party.adults
    await run(conv, { text: '预算改成 500' })
    check('第二轮不丢天数', conv.slots.days === days, `期望 ${days}，实际 ${conv.slots.days}`)
    check('第二轮不丢同行人', conv.slots.party.adults === adults, `期望 ${adults}，实际 ${conv.slots.party.adults}`)
    check('第二轮不丢出发地', conv.slots.origin != null, '出发地被清空')
    check('第二轮新预算生效', conv.slots.budget_cny === 500, `实际 ${conv.slots.budget_cny}`)
  }

  /* 用例 2：缺关键信息第 3 轮仍追问 */
  {
    const conv = newConv()
    conv.ask_round = 2
    setOrigin(conv)
    const events = await run(conv, { text: '阳朔' })
    const names = events.map(e => e.event)
    check('超过 2 轮仍追问', names.includes('ask'), `事件序列 ${names.join(',')}`)
    check('缺信息不出报告', !names.includes('plan'), `事件序列 ${names.join(',')}`)
  }

  /* 用例 3：「2 个人」不被当成「2 天」 */
  {
    const conv = newConv()
    setOrigin(conv)
    const events = await run(conv, { text: '我们2个人' })
    const ask = events.find(e => e.event === 'ask')
    check('「2 个人」不当作 2 天', ask?.data?.slot === 'days', `实际追问 ${ask?.data?.slot ?? '无'}`)
  }

  /* 用例 4：默认值必须标注 */
  {
    const conv = newConv()
    setOrigin(conv)
    const events = await run(conv, { text: '两个人两天' })
    const ev = events.find(e => e.event === 'slots')
    check('缺预算时标注 assumed', ev?.data?.assumed?.includes('budget_cny'),
          `实际 ${JSON.stringify(ev?.data?.assumed)}`)
    check('三项齐备后进入求解', events.some(e => e.event === 'plan'),
          `事件序列 ${events.map(e => e.event).join(',')}`)
  }

  /* 用例 5：origin 禁止默认值 */
  {
    const conv = newConv()
    const events = await run(conv, { choice: { slot: 'origin', value: { __assume__: true } } })
    const err = events.find(e => e.event === 'error')
    check('origin 不能走默认值', err?.data?.code === 'VALIDATION_ERROR',
          `实际 ${events.map(e => e.event).join(',')}`)
  }

  /* 用例 6：交付后重置，下一轮重新收集 */
  {
    const conv = newConv()
    setOrigin(conv)
    await run(conv, { text: '两个人两天' })
    check('交付后清空确认标记', (conv.slots._confirmed ?? []).length === 0,
          `实际 ${JSON.stringify(conv.slots._confirmed)}`)
    check('交付后保留本轮快照', (conv.slots._last_task?.confirmed ?? []).length > 0,
          `实际 ${JSON.stringify(conv.slots._last_task)}`)
    check('交付后重置追问轮次', conv.ask_round === 0, `实际 ${conv.ask_round}`)
  }
} finally {
  await server.close()
}

console.log(failed ? `\n${failed} 项失败` : '\n全部通过')
process.exit(failed ? 1 : 0)
