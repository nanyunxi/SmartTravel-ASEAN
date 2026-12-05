#!/usr/bin/env node
/* 语言包 key 一致性校验（轻量，无第三方依赖；已串入 npm run typecheck）。

规则：
  1. en / vi-VN / zh-CN 是完整语言包：三者的 key 集合必须完全相同，同一 key 的值类型（字符串 / 数组 / 对象）也必须一致。
  2. th-TH 是部分语言包：内容层缺 key 按设计回退 en（i18n.ts 的 missing 策略），所以只要求 th-TH 的每个 key 都存在于 en。
     明示例外见 TH_ORPHANS（历史上遗留的孤儿键，只存在于 th-TH）。
  3. 界面层命名空间 UI_NAMESPACES 在 th-TH 里必须齐全：这些命名空间缺 key 时，DEV 直接抛错、生产才回退 en，
     新增 key 漏译会在开发期把泰语界面打崩。明示例外见 TH_EXEMPT。

用法：node tools/check-locales.mjs   （任何一条不满足即非零退出，并列出差异） */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import ts from 'typescript'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
/* 自测用：CHECK_LOCALES_DIR 指向一份改坏的副本，确认三条规则都能报错 */
const localesDir = process.env.CHECK_LOCALES_DIR ? resolve(process.env.CHECK_LOCALES_DIR) : resolve(root, 'src/locales')
const FULL = ['en', 'vi-VN', 'zh-CN']
const PARTIAL = 'th-TH'

const UI_NAMESPACES = ['app', 'nav', 'lang', 'common', 'errors', 'chat', 'content']
/* 仅 th-TH 有的孤儿键：不在 en 里，界面也没有引用，保留待清理 */
const TH_ORPHANS = new Set([
  'chat.checkinTitle', 'chat.checkinDesc', 'chat.checkinCta', 'chat.checkinDone', 'chat.checkinLogin'
])
/* 界面层里允许 th-TH 缺失的 key：chat.examples 是数组（tm 取值），历史上一直回退 en */
const TH_EXEMPT = new Set(['chat.examples'])

async function loadLocale(name) {
  const file = resolve(localesDir, `${name}.ts`)
  const source = readFileSync(file, 'utf8')
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 }
  })
  const mod = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)
  return mod.default
}

/* 拍平成 dot key；叶子保留值，用于比对类型 */
function flatten(obj, prefix = '', out = new Map()) {
  for (const [k, v] of Object.entries(obj)) {
    const key = prefix ? `${prefix}.${k}` : k
    if (v !== null && typeof v === 'object' && !Array.isArray(v)) flatten(v, key, out)
    else out.set(key, v)
  }
  return out
}

const kindOf = v => (Array.isArray(v) ? 'array' : v === null ? 'null' : typeof v)
const firstNs = key => key.split('.')[0]

const flat = {}
for (const name of [...FULL, PARTIAL]) flat[name] = flatten(await loadLocale(name))

const problems = []
const diff = (a, b) => [...a.keys()].filter(k => !b.has(k))

// 规则 1：三个完整语言包 key 集合全等、类型一致
for (let i = 1; i < FULL.length; i += 1) {
  const base = flat[FULL[0]]
  const other = flat[FULL[i]]
  for (const k of diff(base, other)) problems.push(`规则1：${FULL[i]} 缺少 key「${k}」（en 有）`)
  for (const k of diff(other, base)) problems.push(`规则1：${FULL[i]} 多出 key「${k}」（en 没有）`)
  for (const [k, v] of base) {
    if (other.has(k) && kindOf(other.get(k)) !== kindOf(v)) {
      problems.push(`规则1：${FULL[i]} 的「${k}」类型是 ${kindOf(other.get(k))}，en 是 ${kindOf(v)}`)
    }
  }
}

// 规则 2：th-TH 的 key 都要在 en 里
const en = flat.en
const th = flat['th-TH']
for (const k of diff(th, en)) {
  if (!TH_ORPHANS.has(k)) problems.push(`规则2：th-TH 多出 key「${k}」（en 没有）`)
}
for (const k of TH_ORPHANS) {
  if (!th.has(k)) problems.push(`规则2：例外清单里的「${k}」已不在 th-TH 中，请从 TH_ORPHANS 移除`)
}

// 规则 3：界面层命名空间 th-TH 必须齐全
for (const ns of UI_NAMESPACES) {
  for (const k of en.keys()) {
    if (firstNs(k) !== ns) continue
    if (!th.has(k) && !TH_EXEMPT.has(k)) problems.push(`规则3：界面层命名空间 ${ns} 在 th-TH 缺 key「${k}」（DEV 会直接抛错）`)
  }
}
for (const k of TH_EXEMPT) {
  if (th.has(k)) problems.push(`规则3：例外清单里的「${k}」在 th-TH 已存在，请从 TH_EXEMPT 移除`)
}

if (problems.length) {
  console.error(`[check-locales] 发现 ${problems.length} 处语言包不一致：`)
  for (const p of problems) console.error(`  - ${p}`)
  process.exit(1)
}
const count = map => `${map.size} 个 key`
console.log(`[check-locales] OK — ` + [...FULL, PARTIAL].map(n => `${n} ${count(flat[n])}`).join(' · '))
