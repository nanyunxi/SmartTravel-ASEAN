#!/usr/bin/env node
/* 源码 i18n key 静态校验（无第三方依赖之外的 typescript，仓库已装）。
   背景：check-locales.mjs 只比对语言包之间是否一致，无法发现"代码里引用了不存在的 key"。
   2026-12 曾因此漏掉 ask.time.opt.1000（语言包实际是 1e3），开发态把 AskCard 渲染打崩。

   规则：
     1. 扫 src 下所有 .ts / .vue，收集翻译调用的静态字面量 key：
          $t('k') / t('k') / tc('k') / $tc('k') / label_key: 'k' / title_key: 'k' / desc_key: 'k' / question_key: 'k'
          以及 :key 之外形如 `..._key: 'k'` 的字段。
     2. 静态字面量必须存在于基准语言包 en（含 th-TH 回退到 en 的既有约定）。
     3. 动态 key（模板字符串 / 变量 / 拼接）跳过，但可用 ALLOW_DYNAMIC 白名单声明已知合法的动态前缀。

   用法：node tools/check-i18n-keys.mjs   （发现缺失非零退出） */
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve, relative } from 'node:path'
import ts from 'typescript'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const srcDir = resolve(root, 'src')

/* 已知的动态 key 前缀：代码里以 `${prefix}.${变量}` 形式拼出，静态无法枚举。
   这些前缀对应的完整 key 由运行时数据保证；如需收紧应改为静态映射。 */
const ALLOW_DYNAMIC = [
  'ask.daysOpts.',
  'replan.'
]

/* flatten 语言包为 dot key（复用 check-locales 口径） */
function flatten(obj, prefix = '', out = new Map()) {
  for (const [k, v] of Object.entries(obj)) {
    const key = prefix ? `${prefix}.${k}` : k
    if (v !== null && typeof v === 'object' && !Array.isArray(v)) flatten(v, key, out)
    else out.set(key, v)
  }
  return out
}

async function loadEn() {
  const file = resolve(root, 'src/locales/en.ts')
  const source = readFileSync(file, 'utf8')
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 }
  })
  const mod = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)
  return flatten(mod.default)
}

function walk(dir) {
  const out = []
  for (const name of readdirSync(dir)) {
    const p = resolve(dir, name)
    if (statSync(p).isDirectory()) out.push(...walk(p))
    else if (/\.(ts|vue)$/.test(name)) out.push(p)
  }
  return out
}

const en = await loadEn()
const problems = []
const seen = new Map() // key -> 首个出现位置

/* 匹配静态单引号/双引号字符串里的 i18n key。
   前置边界 (^|[^A-Za-z0-9_$]) 确保只匹配独立的 $t( / t( / tc( / $tc(，
   不会命中 get(、format(、emit( 等以 t 结尾的普通函数调用。 */
const CALL_RE = /(^|[^A-Za-z0-9_$])\$?t(?:c)?\(\s*(['"])([A-Za-z][\w.-]*)\2/g
/* 只针对明确的 i18n key 字段，不扫任意 xxx_key（如 emit 的 'choose'/'less'）。 */
const I18N_FIELDS = '(?:label_key|title_key|desc_key|question_key|reason_key|message_key|note_key|name_key|hint_key)'
const FIELD_RE = new RegExp(`\\b${I18N_FIELDS}\\s*:\\s*(['"])([A-Za-z][\\w.-]*)\\1`, 'g')

for (const file of walk(srcDir)) {
  const src = readFileSync(file, 'utf8')
  const rel = relative(root, file).replace(/\\/g, '/')

  for (const re of [CALL_RE, FIELD_RE]) {
    re.lastIndex = 0
    let m
    while ((m = re.exec(src)) !== null) {
      const key = re === CALL_RE ? m[3] : m[2]
      /* 跳过动态前缀白名单 */
      if (ALLOW_DYNAMIC.some(p => key.startsWith(p))) continue
      const line = src.slice(0, m.index).split('\n').length
      if (!seen.has(key)) seen.set(key, `${rel}:${line}`)
      if (!en.has(key)) problems.push(`「${key}」在 en 语言包不存在（${rel}:${line}）`)
    }
  }
}

if (problems.length) {
  console.error(`[check-i18n-keys] 发现 ${problems.length} 处源码引用了不存在的 i18n key：`)
  for (const p of problems) console.error(`  - ${p}`)
  process.exit(1)
}
console.log(`[check-i18n-keys] OK — 源码 ${seen.size} 个静态 key 全部在 en 语言包中存在`)
