// Merge translated batches back into src/data/scenic-i18n/*.json and refresh source hashes.
import path from 'node:path'
import { pathToFileURL } from 'node:url'
import {
  CATEGORIES, TRANSLATED_DIR, loadTranslations, loadManifest, saveTranslations, saveManifest,
  buildRows, readJson, tri, normalizeTri, sourceHash, coverageReport
} from './lib.mjs'

export function applyTranslations() {
  const translated = {}
  for (const category of CATEGORIES) {
    translated[category] = readJson(path.join(TRANSLATED_DIR, `${category}.json`), {})
  }

  const problems = []
  const current = loadTranslations()
  const manifest = loadManifest()

  for (const category of CATEGORIES) {
    for (const [key, value] of Object.entries(translated[category])) {
      if (category === 'facts') {
        for (const [field, triValue] of Object.entries(value || {})) {
          if (!tri(triValue)) { problems.push(`facts:${key}.${field}`); continue }
          current.facts[key] ||= {}
          current.facts[key][field] = normalizeTri(triValue)
        }
      } else if (!tri(value)) {
        problems.push(`${category}:${key}`)
      } else {
        current[category][key] = normalizeTri(value)
      }
    }
  }

  if (problems.length) {
    throw new Error(`Refusing to write; ${problems.length} invalid translation(s): ${problems.slice(0, 10).join(', ')}`)
  }

  // Record hashes for every complete translation so later scans skip unchanged sources.
  for (const row of buildRows()) {
    if (tri(current.names[row.id])) manifest.names[row.id] = sourceHash(row.name)
    if (tri(current.addresses[row.id])) manifest.addresses[row.id] = sourceHash(row.address)
    if (row.openHours && tri(current.facts[row.id]?.openHours)) manifest.facts[`${row.id}.openHours`] = sourceHash(row.openHours)
    if (row.ticket && tri(current.facts[row.id]?.ticket)) manifest.facts[`${row.id}.ticket`] = sourceHash(row.ticket)
    for (const name of row.sources) {
      if (tri(current.sources[name])) manifest.sources[name] = sourceHash(name)
    }
  }

  saveTranslations(current)
  saveManifest(manifest)
  return coverageReport()
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const report = applyTranslations()
  console.log('Applied translated batches. Coverage:')
  console.log(JSON.stringify(report, null, 2))
}
