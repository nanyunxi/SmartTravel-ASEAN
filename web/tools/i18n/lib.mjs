// Shared core for the incremental four-language translation tool.
// Source data lives in src/data/scenic*.json; translations live in src/data/scenic-i18n/*.json.
import fs from 'node:fs'
import path from 'node:path'
import crypto from 'node:crypto'

export const TOOLS_DIR = path.resolve(import.meta.dirname)
export const ROOT = path.resolve(TOOLS_DIR, '../..')
export const I18N_DIR = path.join(ROOT, 'src/data/scenic-i18n')
export const WORK_DIR = path.join(ROOT, '.i18n-work')
export const PENDING_DIR = path.join(WORK_DIR, 'pending')
export const TRANSLATED_DIR = path.join(PENDING_DIR, 'translated')
export const MANIFEST_PATH = path.join(I18N_DIR, 'manifest.json')
export const CATEGORIES = ['names', 'addresses', 'facts', 'sources']

const CITY_KEYS = {
  桂林市: 'guilin', 南宁市: 'nanning', 柳州市: 'liuzhou', 梧州市: 'wuzhou', 北海市: 'beihai',
  防城港市: 'fangchenggang', 钦州市: 'qinzhou', 贵港市: 'guigang', 玉林市: 'yulin', 百色市: 'baise',
  贺州市: 'hezhou', 河池市: 'hechi', 来宾市: 'laibin', 崇左市: 'chongzuo'
}

function hash8(value) {
  let h = 2166136261
  for (let i = 0; i < value.length; i += 1) { h ^= value.charCodeAt(i); h = Math.imul(h, 16777619) }
  return (h >>> 0).toString(36).padStart(7, '0').slice(-7)
}

export function sourceHash(value) {
  return crypto.createHash('sha1').update(String(value ?? '')).digest('hex').slice(0, 12)
}

export function readJson(file, fallback) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')) } catch { return fallback }
}

export function writeJson(file, data) {
  fs.mkdirSync(path.dirname(file), { recursive: true })
  fs.writeFileSync(file, JSON.stringify(data, null, 2) + '\n')
}

export const tri = v => !!v && typeof v === 'object' && ['en', 'vi', 'th'].every(k => typeof v[k] === 'string' && v[k].trim().length > 0)

// Keep the proper-noun rendering of the region identical across languages.
export function normalizeTri(v) {
  if (!tri(v)) return v
  const out = { ...v }
  out.vi = out.vi.replace(/\bGuangxi\b/g, 'Quảng Tây')
  out.th = out.th.replace(/\bGuangxi\b/g, 'กว่างซี')
  return out
}

// Rebuild the exact id -> source-value mapping that fields.ts consumers use.
export function buildRows() {
  const scenicDir = path.join(ROOT, 'src/data/scenic')
  const detailDir = path.join(ROOT, 'src/data/scenic-details')
  const destSrc = fs.readFileSync(path.join(ROOT, 'src/data/destinations.ts'), 'utf8')
  const districtSlug = {}
  for (const m of destSrc.matchAll(/\{ slug: '([^']+)', zh: '([^']+)'/g)) districtSlug[m[2]] = m[1]

  const rows = []
  for (const file of fs.readdirSync(scenicDir).filter(f => f.endsWith('.json') && !['index.json', 'quality-report.json'].includes(f))) {
    for (const record of JSON.parse(fs.readFileSync(path.join(scenicDir, file), 'utf8'))) {
      const city = CITY_KEYS[record.city]
      if (!city) continue
      const id = `${city}-${districtSlug[record.district] || `d-${hash8(record.district)}`}-${hash8(record.name)}`
      const detailPath = path.join(detailDir, `${id}.json`)
      const detail = fs.existsSync(detailPath) ? readJson(detailPath, {}) : {}
      rows.push({
        id,
        name: record.name,
        address: detail.address || record.address || '',
        openHours: detail.openHours || '',
        ticket: detail.ticket || '',
        sources: [detail.source?.name, detail.basicSource?.name].filter(Boolean)
      })
    }
  }
  return rows
}

export function loadTranslations() {
  const result = {}
  for (const category of CATEGORIES) {
    result[category] = readJson(path.join(I18N_DIR, `${category}.json`), { items: {} }).items || {}
  }
  return result
}

export function saveTranslations(map, generatedAt = new Date().toISOString().slice(0, 10)) {
  const sources = {
    names: 'src/data/scenic/*.json · name',
    addresses: 'src/data/scenic-details/*.json · address',
    facts: 'src/data/scenic-details/*.json · openHours/ticket',
    sources: 'src/data/scenic-details/*.json · source.name'
  }
  for (const category of CATEGORIES) {
    writeJson(path.join(I18N_DIR, `${category}.json`), {
      machineTranslated: true,
      generatedAt,
      source: sources[category],
      items: map[category]
    })
  }
}

export function loadManifest() {
  return readJson(MANIFEST_PATH, { version: 1, generatedAt: '', names: {}, addresses: {}, facts: {}, sources: {} })
}

export function saveManifest(manifest) {
  manifest.version = 1
  manifest.generatedAt = new Date().toISOString().slice(0, 10)
  writeJson(MANIFEST_PATH, manifest)
}

// Returns pending source values grouped by category. Existing complete translations
// with an unchanged source hash are treated as up to date and never re-sent.
export function buildPending() {
  const rows = buildRows()
  const current = loadTranslations()
  const manifest = loadManifest()
  const pending = { names: {}, addresses: {}, facts: {}, sources: {} }
  const stats = { rows: rows.length, names: 0, addresses: 0, facts: 0, sources: 0 }

  for (const row of rows) {
    if (row.name && (!tri(current.names[row.id]) || manifest.names[row.id] !== sourceHash(row.name))) {
      pending.names[row.id] = row.name
      stats.names += 1
    }
    if (row.address && (!tri(current.addresses[row.id]) || manifest.addresses[row.id] !== sourceHash(row.address))) {
      pending.addresses[row.id] = row.address
      stats.addresses += 1
    }
    if (row.openHours || row.ticket) {
      for (const field of ['openHours', 'ticket']) {
        const key = `${row.id}.${field}`
        if (row[field] && (!tri(current.facts[row.id]?.[field]) || manifest.facts[key] !== sourceHash(row[field]))) {
          pending.facts[row.id] ||= {}
          pending.facts[row.id][field] = row[field]
          stats.facts += 1
        }
      }
    }
    for (const name of row.sources) {
      if (!tri(current.sources[name]) || manifest.sources[name] !== sourceHash(name)) {
        pending.sources[name] = name
        stats.sources += 1
      }
    }
  }
  return { rows, current, manifest, pending, stats }
}

// Translation prompt material: the binding policy plus the term base.
export function promptContext() {
  const policy = fs.readFileSync(path.join(TOOLS_DIR, 'policy.json'), 'utf8')
  const glossary = readJson(path.join(I18N_DIR, 'glossary.json'), {})
  const districts = readJson(path.join(I18N_DIR, 'districts.json'), { items: {} }).items || {}
  return [
    policy,
    'BINDING GLOSSARY (exact forms):\n' + JSON.stringify(glossary, null, 2),
    'DISTRICT RENDERINGS (exact forms):\n' + JSON.stringify(districts, null, 2)
  ].join('\n\n')
}

export function coverageReport() {
  const current = loadTranslations()
  const rows = buildRows()
  const count = map => Object.values(map).filter(tri).length
  let openHours = 0
  let tickets = 0
  for (const value of Object.values(current.facts)) {
    if (tri(value.openHours)) openHours += 1
    if (tri(value.ticket)) tickets += 1
  }
  const intros = {}
  for (const lang of ['en', 'vi', 'th']) {
    intros[lang] = Object.keys(readJson(path.join(I18N_DIR, `${lang}.json`), { items: {} }).items || {}).length
  }
  return {
    scenicRecords: rows.length,
    names: { total: Object.keys(current.names).length, complete: count(current.names) },
    addresses: { total: Object.keys(current.addresses).length, complete: count(current.addresses) },
    facts: { records: Object.keys(current.facts).length, openHours, ticket: tickets },
    sources: { total: Object.keys(current.sources).length, complete: count(current.sources) },
    intros
  }
}
