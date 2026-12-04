// Detect Chinese source values that have no complete en/vi/th translation.
// Writes pending batches to .i18n-work/pending/ for the translator or for manual fill.
import path from 'node:path'
import { buildPending, PENDING_DIR, writeJson, CATEGORIES, coverageReport } from './lib.mjs'

const { pending, stats } = buildPending()
for (const category of CATEGORIES) {
  writeJson(path.join(PENDING_DIR, `${category}.json`), pending[category])
}

console.log('Pending translation items:')
for (const category of CATEGORIES) console.log(`  ${category}: ${stats[category]}`)
console.log(`\nBatches written to ${PENDING_DIR}`)
const total = CATEGORIES.reduce((sum, category) => sum + stats[category], 0)
if (total === 0) console.log('All source values are translated and up to date.')
else console.log(`${total} item(s) need translation.`)
console.log('\nCoverage:', JSON.stringify(coverageReport(), null, 2))
