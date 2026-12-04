// 景区名拼音全拼生成脚本（离线一次性工具，C3）：
// 读 src/data/scenic/*.json 的台账名称，生成 src/data/scenic-pinyin.json：
//   { [scenicId]: "quianwei..." }（无声调、无分隔的小写全拼，供全局搜索匹配）
// scenicId 算法与 src/data/scenic/index.ts getScenicId 完全一致（hash8 + 区县 slug）。
// 运行：node tools/scenic-pinyin-gen.mjs
// 依赖 pinyin-pro（devDependency，仅此脚本使用，不进运行时）。
import fs from 'node:fs'
import path from 'node:path'
import { pinyin } from 'pinyin-pro'

const root = path.resolve(process.cwd(), 'src/data')

/* ---- 与 src/data/scenic/index.ts 一致的 ID 算法 ---- */
function hash8(value) {
  let hash = 2166136261
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index)
    hash = Math.imul(hash, 16777619)
  }
  return (hash >>> 0).toString(36).padStart(7, '0').slice(-7)
}

const cityKeyByChinese = {
  桂林市: 'guilin', 南宁市: 'nanning', 柳州市: 'liuzhou', 梧州市: 'wuzhou', 北海市: 'beihai',
  防城港市: 'fangchenggang', 钦州市: 'qinzhou', 贵港市: 'guigang', 玉林市: 'yulin', 百色市: 'baise',
  贺州市: 'hezhou', 河池市: 'hechi', 来宾市: 'laibin', 崇左市: 'chongzuo'
}

/* 从 destinations.ts 解析每个市的「区县 zh → slug」映射（避免在 node 里 import TS） */
function districtMapFromDestinations() {
  const src = fs.readFileSync(path.resolve(process.cwd(), 'src/data/destinations.ts'), 'utf8')
  const map = {}
  for (const block of src.split(/key:\s*'/).slice(1)) {
    const key = block.slice(0, block.indexOf("'"))
    const pairs = [...block.matchAll(/slug:\s*'([^']+)'\s*,\s*zh:\s*'([^']+)'/g)]
    map[key] = Object.fromEntries(pairs.map(([, slug, zh]) => [zh, slug]))
  }
  return map
}

const districtMap = districtMapFromDestinations()

function districtSlug(cityKey, zh) {
  return districtMap[cityKey]?.[zh] ?? `d-${hash8(zh)}`
}

function scenicId(record) {
  const cityKey = cityKeyByChinese[record.city] ?? 'unknown'
  return `${cityKey}-${districtSlug(cityKey, record.district)}-${hash8(record.name)}`
}

/* ---- 拼音：无声调全拼，去掉非字母（保留 ASCII 词，如 OtG/1986 等罕见情形） ---- */
function pinyinFull(name) {
  return pinyin(name, { toneType: 'none', type: 'array', nonZh: 'consecutive', v: true })
    .join('')
    .toLowerCase()
    .replace(/[^a-z0-9]/g, '')
}

/* ---- 遍历台账 ---- */
const out = {}
let count = 0
for (const file of fs.readdirSync(path.join(root, 'scenic'))) {
  if (!file.endsWith('.json') || file === 'index.json' || file === 'quality-report.json') continue
  const records = JSON.parse(fs.readFileSync(path.join(root, 'scenic', file), 'utf8'))
  if (!Array.isArray(records)) continue
  for (const record of records) {
    const id = scenicId(record)
    out[id] = pinyinFull(record.name)
    count++
  }
}

fs.writeFileSync(path.join(root, 'scenic-pinyin.json'), JSON.stringify(out, null, 1) + '\n')
console.log(`scenic-pinyin.json written: ${count} records, ${Object.keys(out).length} unique ids`)
