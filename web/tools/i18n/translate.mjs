// Incremental translator: sends only pending items to an OpenAI-compatible LLM API.
// Configure I18N_LLM_API_KEY (required), I18N_LLM_BASE_URL, I18N_LLM_MODEL, I18N_BATCH_SIZE.
// Without a key this script only exports pending batches; WorkBuddy can fill them and
// `npm run i18n:apply` merges the result back.
import path from 'node:path'
import { buildPending, promptContext, writeJson, TRANSLATED_DIR, CATEGORIES } from './lib.mjs'
import { applyTranslations } from './apply.mjs'

const key = process.env.I18N_LLM_API_KEY
const baseUrl = (process.env.I18N_LLM_BASE_URL || 'https://api.openai.com/v1').replace(/\/$/, '')
const model = process.env.I18N_LLM_MODEL || 'gpt-4o-mini'
const batchSize = Number(process.env.I18N_BATCH_SIZE || 30)
const { pending, stats } = buildPending()
const total = CATEGORIES.reduce((sum, category) => sum + stats[category], 0)

if (total === 0) {
  console.log('Nothing to translate: all source values are covered.')
  process.exit(0)
}

console.log(`Pending items: ${CATEGORIES.map(c => `${c}=${stats[c]}`).join(', ')}`)

if (!key) {
  console.log('\nI18N_LLM_API_KEY is not set, so no API calls will be made.')
  console.log('Pending batches are in .i18n-work/pending/.')
  console.log('In WorkBuddy, ask to fill those batches, then run: npm run i18n:apply')
  process.exit(2)
}

function parseJson(text) {
  const cleaned = String(text).replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/, '').trim()
  return JSON.parse(cleaned)
}

async function chat(batch, instruction, attempt = 1) {
  const response = await fetch(`${baseUrl}/chat/completions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${key}` },
    body: JSON.stringify({
      model,
      temperature: 0,
      messages: [
        { role: 'system', content: `${promptContext()}\n\n${instruction}` },
        { role: 'user', content: JSON.stringify(batch) }
      ]
    })
  })
  if (!response.ok) {
    const body = await response.text()
    if (response.status >= 500 && attempt < 3) return chat(batch, instruction, attempt + 1)
    throw new Error(`LLM API ${response.status}: ${body.slice(0, 300)}`)
  }
  const data = await response.json()
  return parseJson(data.choices?.[0]?.message?.content || '')
}

const instruction = 'Translate EVERY input value into en, vi and th. Return ONLY a JSON object with exactly the SAME keys as the input, each value {"en":"...","vi":"...","th":"..."}. No markdown, no explanation, no omitted keys.'

const translated = { names: {}, addresses: {}, facts: {}, sources: {} }
for (const category of CATEGORIES) {
  const entries = Object.entries(pending[category])
  for (let i = 0; i < entries.length; i += batchSize) {
    const batch = Object.fromEntries(entries.slice(i, i + batchSize))
    const result = await chat(batch, instruction)
    const missing = Object.keys(batch).filter(k => !result[k])
    if (missing.length) throw new Error(`${category} batch ${i}: translator omitted ${missing.length} key(s), e.g. ${missing[0]}`)
    Object.assign(translated[category], result)
    console.log(`  ${category}: ${Math.min(i + batchSize, entries.length)}/${entries.length}`)
  }
  writeJson(path.join(TRANSLATED_DIR, `${category}.json`), translated[category])
}

const report = applyTranslations()
console.log('Translation applied. Coverage:')
console.log(JSON.stringify(report, null, 2))
