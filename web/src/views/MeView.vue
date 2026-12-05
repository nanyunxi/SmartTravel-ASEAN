<script setup lang="ts">
import { computed, ref, watch, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { Switch as VanSwitch } from 'vant'
import { api } from '@/api/client'
import type { CityVisit, SpotVisit } from '@/api/mock/footprints'
import { clearFootprint, loadFootprints } from '@/api/mock/footprints'
import { clearAccountMemory, clearPreferences, defaultPreferences, loadPreferences, savePreferences, type TravelPreferences } from '@/api/mock/preferences'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import LangSwitch from '@/components/LangSwitch.vue'
import Icon from '@/components/Icon.vue'
import GuangxiFootprintMap, { type CityFootprintVisit } from '@/components/GuangxiFootprintMap.vue'
import MeContributionList from '@/components/MeContributionList.vue'

const router = useRouter()
const { t } = useI18n()
const auth = useAuthStore()
const ui = useUiStore()

const cityVisits = ref<CityVisit[]>([])
const spotVisits = ref<SpotVisit[]>([])
const prefs = ref<TravelPreferences>(loadPreferences(auth.locale))
const selectedCity = ref('')
const mapNotice = ref(false)
const savedHint = ref(false)
const accountHint = ref(false)
let hintTimer: ReturnType<typeof setTimeout> | null = null

const visits = computed<Record<string, CityFootprintVisit>>(() => Object.fromEntries(cityVisits.value
  .filter(item => item.visits > 0)
  .map(item => [item.cityId, { count: item.visits, lastVisitAt: item.lastVisitAt }])))
const summary = computed(() => ({
  cities: Object.values(visits.value).filter(item => item.count > 0).length,
  spots: spotVisits.value.length
}))
/* 足迹时间线：最近去过（按 lastVisitAt 倒序，最多 5 条） */
const recentSpots = computed(() => [...spotVisits.value]
  .filter(item => item.visits > 0)
  .sort((a, b) => b.lastVisitAt.localeCompare(a.lastVisitAt))
  .slice(0, 5))
/* 最近去过的「点亮 XX」徽标：作为可点击入口，滚动到对应足迹区域 */
function jumpBadge(key: string) {
  const target = document.getElementById(key === 'city' ? 'me-map-title' : 'me-footprint-title')
  target?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
const badges = computed(() => [
  { key: 'city', on: summary.value.cities >= 5, label: t('me.footprint.cityBadge') },
  { key: 'spot', on: summary.value.spots >= 10, label: t('me.footprint.spotBadge') }
])
const joinedDays = computed(() => {
  if (!auth.user) return 0
  const key = `zhiyou.v1.joinedAt.${auth.user.id}`
  let value = localStorage.getItem(key)
  if (!value) {
    value = auth.user.id === 2 ? '2026-06-18' : auth.user.id === 3 ? '2026-07-02' : new Date().toISOString()
    localStorage.setItem(key, value)
  }
  return Math.max(1, Math.floor((Date.now() - new Date(value).getTime()) / 86400_000))
})
/* 我的行程入口：显示当前账号行程数量（真实后端读镜像，随列表加载更新） */
const tripsCount = computed(() => api.listMyItineraries().length)
/* 真实后端：挂载时重新拉取行程列表（GET /itineraries）；mock 直接读本地库 */
onMounted(() => { void api.refreshItineraries().catch(e => ui.handleApiError(e)) })

function refreshFootprints() {
  const data = loadFootprints()
  cityVisits.value = data.cityVisits
  spotVisits.value = data.spotVisits
}

function selectMapCity(slug: string) {
  if (!slug) {
    selectedCity.value = ''
    return
  }
  if (!auth.isLoggedIn) {
    mapNotice.value = true
    return
  }
  mapNotice.value = false
  selectedCity.value = selectedCity.value === slug ? '' : slug
}

function maskEmail(email: string) {
  const [name, domain] = email.split('@')
  if (!domain) return email
  return `${name.slice(0, 1)}***${name.slice(-1)}@${domain}`
}

function hint(account = false) {
  const target = account ? accountHint : savedHint
  target.value = true
  if (hintTimer) clearTimeout(hintTimer)
  hintTimer = setTimeout(() => { target.value = false }, 1200)
}

function updatePrefs(patch: Partial<TravelPreferences>) {
  prefs.value = { ...prefs.value, ...patch }
  savePreferences(prefs.value)
  hint()
}

function toggleCompanion(value: 'elders' | 'children') {
  const current = prefs.value.companions
  updatePrefs({ companions: current.includes(value) ? current.filter(item => item !== value) : [...current, value] })
}

function toggleDiet(value: 'halal' | 'vegetarian' | 'no_spicy') {
  const current = prefs.value.diet
  updatePrefs({ diet: current.includes(value) ? current.filter(item => item !== value) : [...current, value] })
}

watch(() => auth.locale, locale => {
  prefs.value = { ...prefs.value, locale }
  savePreferences(prefs.value)
})

async function clearPrefs() {
  const ok = await ui.confirm('', t('me.pref.clearConfirm'))
  if (!ok) return
  clearPreferences()
  prefs.value = defaultPreferences(auth.locale)
  hint()
}

async function clearMemory() {
  const ok = await ui.confirm('', t('me.account.clearMemoryConfirm'))
  if (!ok) return
  clearAccountMemory()
  hint(true)
}

/* 长期记忆开关（设计文档 §5.6）：关闭后不再记住偏好与足迹，已有记录 7 天自然过期 */
async function toggleMemory(value: boolean) {
  await auth.patch({ memory_enabled: value })
  hint(true)
}

async function clearFootprints() {
  const ok = await ui.confirm('', t('me.account.clearFootprintConfirm'))
  if (!ok) return
  clearFootprint()
  cityVisits.value = []
  spotVisits.value = []
  selectedCity.value = ''
  mapNotice.value = false
  hint(true)
}

function exportData() {
  const payload = {
    exported_at: new Date().toISOString(),
    user: auth.user,
    preferences: prefs.value,
    footprints: { city_visits: cityVisits.value, spot_visits: spotVisits.value },
    feedback: api.listFeedback().filter(item => item.user_id === auth.user?.id),
    itineraries: api.listMyItineraries()
  }
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = 'smarttravel-my-data.json'
  anchor.click()
  URL.revokeObjectURL(url)
  hint(true)
}

function logout() {
  auth.logout()
  router.push('/')
}

async function clearLocalData() {
  const ok = await ui.confirm('', t('me.account.clearLocalConfirm'))
  if (!ok) return
  for (const storage of [localStorage, sessionStorage]) {
    const keys: string[] = []
    for (let i = 0; i < storage.length; i += 1) keys.push(storage.key(i) ?? '')
    for (const item of keys) if (item.startsWith('zhiyou')) storage.removeItem(item)
  }
  window.location.reload()
}

refreshFootprints()
</script>

<template>
  <div class="me">
    <header class="topbar me__top">
      <h1 class="topbar__title">{{ $t('me.title') }}</h1>
      <LangSwitch chips />
    </header>
    <div class="me__body">
      <button v-if="!auth.isLoggedIn" type="button" class="me__id card me__id--guest" @click="router.push({ path: '/login', query: { next: '/me' } })">
        <span class="seal seal--lg">客</span>
        <span class="me__idtext"><b>{{ $t('me.guest') }}</b><span>{{ $t('me.account.guestHint') }}</span></span>
        <span class="me__idarrow"><Icon name="chevron" :size="16" /></span>
      </button>
      <section v-else class="me__id card">
        <span class="seal seal--lg">{{ (auth.user?.display_name ?? 'U').slice(0, 1).toUpperCase() }}</span>
        <div class="me__idtext">
          <b>{{ auth.user?.display_name }}</b>
          <span>{{ maskEmail(auth.user?.email ?? '') }}</span>
          <small>{{ $t('me.account.joined', { n: joinedDays }) }}</small>
        </div>
        <span class="tag tag--jade">{{ auth.isAdmin ? $t('me.roleAdmin') : $t('me.roleUser') }}</span>
      </section>

      <section class="me__sec card" aria-labelledby="me-summary-title">
        <h2 id="me-summary-title" class="me__sectitle">{{ $t('me.summary.title') }}</h2>
        <div class="me__summary" :class="{ 'me__summary--guest': !auth.isLoggedIn }">
          <div><span>{{ $t('me.summary.cities') }}</span><b>{{ summary.cities }}</b></div>
          <div><span>{{ $t('me.summary.spots') }}</span><b>{{ summary.spots }}</b></div>
          <button v-if="!auth.isLoggedIn" type="button" class="me__summarylogin" @click="router.push({ path: '/login', query: { next: '/me' } })">{{ $t('me.summary.login') }}</button>
        </div>
        <button type="button" class="me__trips" @click="router.push('/trips')">
          <span>{{ $t('me.tripsEntry') }}</span>
          <span class="me__tripsmeta"><b class="num">{{ tripsCount }}</b><Icon name="chevron" :size="14" /></span>
        </button>
        <button type="button" class="me__trips" @click="router.push('/services')">
          <span>{{ $t('me.servicesEntry') }}</span>
          <span class="me__tripsmeta"><Icon name="chevron" :size="14" /></span>
        </button>
      </section>

      <section class="me__sec me__sec--map" aria-labelledby="me-map-title">
        <h2 id="me-map-title" class="me__sectitle">{{ $t('me.map.title') }}</h2>
        <GuangxiFootprintMap :visits="visits" :selected="selectedCity || undefined" @select="selectMapCity">
          <template v-if="!auth.isLoggedIn" #info>{{ mapNotice ? $t('me.map.loginRequired') : $t('me.map.loginToSave') }}</template>
        </GuangxiFootprintMap>
      </section>

      <section v-if="auth.isLoggedIn" class="me__sec card" aria-labelledby="me-footprint-title">
        <h2 id="me-footprint-title" class="me__sectitle">{{ $t('me.footprint.title') }}</h2>
        <div class="me__badges">
        <button
          v-for="badge in badges" :key="badge.key" type="button"
          class="me__badge" :class="{ 'me__badge--on': badge.on }"
          :aria-label="badge.label" @click="jumpBadge(badge.key)"
        >
          <Icon name="flag" :size="12" /> {{ badge.label }}
        </button>
        </div>
        <ul v-if="recentSpots.length" class="me__recent">
          <li v-for="spot in recentSpots" :key="spot.spotId" class="me__recentitem">
            <span class="me__recentname">{{ spot.name }}</span>
            <small class="num">{{ $t('me.map.recent', { date: spot.lastVisitAt }) }}</small>
          </li>
        </ul>
        <p v-else class="me__hint">{{ $t('me.footprint.empty') }}</p>
      </section>

      <section class="me__sec card" aria-labelledby="me-pref-title">
        <h2 id="me-pref-title" class="me__sectitle">{{ $t('me.pref.title') }}</h2>
        <p class="me__hint">{{ $t('me.pref.hint') }}</p>
        <div class="me__prefs">
          <div class="pref">
            <span><b>{{ $t('me.pref.rhythm') }}</b><small>{{ $t('me.pref.rhythmDesc') }}</small></span>
            <div class="pref__options" role="radiogroup" :aria-label="$t('me.pref.rhythm')">
              <button type="button" class="chip" :class="{ 'chip--on': prefs.rhythm === 'relaxed' }" role="radio" :aria-checked="prefs.rhythm === 'relaxed'" @click="updatePrefs({ rhythm: 'relaxed' })">{{ $t('me.pref.relaxed') }}</button>
              <button type="button" class="chip" :class="{ 'chip--on': prefs.rhythm === 'intensive' }" role="radio" :aria-checked="prefs.rhythm === 'intensive'" @click="updatePrefs({ rhythm: 'intensive' })">{{ $t('me.pref.intensive') }}</button>
            </div>
          </div>

          <div class="pref">
            <span><b>{{ $t('me.pref.companions') }}</b></span>
            <div class="pref__options">
              <button v-for="item in (['elders', 'children'] as const)" :key="item" type="button" class="chip" :class="{ 'chip--on': prefs.companions.includes(item) }" :aria-pressed="prefs.companions.includes(item)" @click="toggleCompanion(item)">{{ $t(`me.pref.${item}`) }}</button>
            </div>
          </div>

          <div class="pref">
            <span><b>{{ $t('me.pref.budget') }}</b></span>
            <div class="pref__options" role="radiogroup" :aria-label="$t('me.pref.budget')">
              <button v-for="item in (['economy', 'comfort', 'unlimited'] as const)" :key="item" type="button" class="chip" :class="{ 'chip--on': prefs.budget === item }" role="radio" :aria-checked="prefs.budget === item" @click="updatePrefs({ budget: item })">{{ $t(`me.pref.${item}`) }}</button>
            </div>
          </div>

          <div class="pref">
            <span><b>{{ $t('me.pref.diet') }}</b></span>
            <div class="pref__options">
              <button v-for="item in (['halal', 'vegetarian', 'noSpicy'] as const)" :key="item" type="button" class="chip" :class="{ 'chip--on': prefs.diet.includes(item === 'noSpicy' ? 'no_spicy' : item) }" :aria-pressed="prefs.diet.includes(item === 'noSpicy' ? 'no_spicy' : item)" @click="toggleDiet(item === 'noSpicy' ? 'no_spicy' : item)">{{ $t(`me.pref.${item}`) }}</button>
            </div>
          </div>

          <div class="pref">
            <span><b>{{ $t('me.pref.strength') }}</b></span>
            <div class="pref__options" role="radiogroup" :aria-label="$t('me.pref.strength')">
              <button v-for="item in (['normal', 'weak'] as const)" :key="item" type="button" class="chip" :class="{ 'chip--on': prefs.strength === item }" role="radio" :aria-checked="prefs.strength === item" @click="updatePrefs({ strength: item })">{{ $t(`me.pref.${item}`) }}</button>
            </div>
          </div>
        </div>
        <div class="me__inlinehint" aria-live="polite">{{ savedHint ? $t('me.pref.saved') : '' }}</div>
        <button type="button" class="me__textbtn" @click="clearPrefs">{{ $t('me.pref.clear') }}</button>
      </section>

      <section class="me__sec card" aria-labelledby="me-contribution-title">
        <h2 id="me-contribution-title" class="me__sectitle">{{ $t('me.contribution.title') }}</h2>
        <MeContributionList />
      </section>

      <section class="me__sec card" aria-labelledby="me-account-title">
        <h2 id="me-account-title" class="me__sectitle">{{ $t('me.account.title') }}</h2>
        <template v-if="auth.isLoggedIn">
          <div class="accountrow"><span>{{ $t('me.account.email') }}</span><small>{{ maskEmail(auth.user?.email ?? '') }}</small></div>
          <div class="accountrow accountrow--switch">
            <span>{{ $t('me.account.memoryToggle') }}</span>
            <van-switch :model-value="auth.user?.memory_enabled ?? true" size="22px" aria-label="memory toggle" @update:model-value="toggleMemory" />
          </div>
          <p class="me__memorynote">{{ $t('me.account.memoryDesc') }}</p>
          <button type="button" class="accountrow accountrow--button" @click="exportData"><span>{{ $t('me.account.export') }}</span><small>{{ $t('me.account.exportDesc') }}</small></button>
          <button type="button" class="accountrow accountrow--button" @click="clearMemory"><span>{{ $t('me.account.clearMemory') }}</span><small>{{ $t('me.account.clearMemoryDesc') }}</small></button>
          <button type="button" class="accountrow accountrow--button" @click="clearFootprints"><span>{{ $t('me.account.clearFootprint') }}</span><small>{{ $t('me.account.clearFootprintDesc') }}</small></button>
          <button type="button" class="accountrow accountrow--button accountrow--danger" @click="logout"><span>{{ $t('me.account.logout') }}</span><small>{{ $t('me.account.logoutDesc') }}</small></button>
        </template>
        <template v-else>
          <p class="me__guestmode">{{ $t('me.account.guestMode') }}</p>
          <button type="button" class="accountrow accountrow--button" @click="router.push('/login')"><span>{{ $t('me.account.loginRegister') }}</span><small>{{ $t('me.account.loginRegisterDesc') }}</small></button>
          <button type="button" class="accountrow accountrow--button accountrow--danger" @click="clearLocalData"><span>{{ $t('me.account.clearLocal') }}</span><small>{{ $t('me.account.clearLocalDesc') }}</small></button>
        </template>
        <div class="me__inlinehint" aria-live="polite">{{ accountHint ? $t('me.account.done') : '' }}</div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.me { min-height: 100vh; background: var(--paper); }
.me__top { gap: 8px; }
.me__top .topbar__title { flex: 1; min-width: 0; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.me__top :deep(.lang) { flex: none; }
.me__body { max-width: var(--app-max); margin: 0 auto; padding: 12px 14px calc(var(--tabbar-h) + env(safe-area-inset-bottom) + 24px); display: flex; flex-direction: column; gap: 12px; }
.me__id { display: flex; align-items: center; gap: 13px; width: 100%; min-height: 82px; padding: 15px 16px; background: var(--ink-900); border: none; color: var(--text-inverse); text-align: left; }
.me__id--guest { cursor: pointer; }
.me__idtext { display: flex; flex: 1; min-width: 0; flex-direction: column; }
.me__idtext b { font-family: var(--font-display); font-size: 16px; font-weight: 800; }
.me__idtext span { overflow: hidden; color: rgba(255, 255, 255, .82); font-size: 12px; line-height: 1.5; text-overflow: ellipsis; white-space: nowrap; }
.me__idtext small { margin-top: 2px; color: rgba(255, 255, 255, .68); font-size: 10.5px; }
.me__id .tag--jade { background: rgba(255, 255, 255, .14); color: var(--text-inverse); }
.me__idarrow { display: grid; place-items: center; width: 44px; height: 44px; color: #fff; }
.me__sec { min-width: 0; padding: 14px; }
.me__sec--map { padding: 0; border: 0; background: transparent; box-shadow: none; }
.me__sec--map .me__sectitle { padding: 14px 0 0; }
.me__sectitle { margin-bottom: 10px; color: var(--ink-900); font-size: 15px; font-weight: 800; }
.me__summary { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.me__summary--guest { grid-template-columns: repeat(2, minmax(0, 1fr)) auto; }
.me__summary > div { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.me__summary span { color: var(--text-3); font-size: 13px; }
.me__summary b { color: var(--ink-900); font-size: 22px; font-weight: 700; line-height: 1.25; }
.me__summarylogin { min-height: 44px; padding: 0 4px; border: 0; background: transparent; color: var(--mini-primary-deep); font-size: 12px; font-weight: 650; cursor: pointer; white-space: nowrap; }
.me__trips { display: flex; align-items: center; justify-content: space-between; gap: 10px; width: 100%; min-height: 44px; margin-top: 10px; padding: 8px 10px; border: 1px solid var(--line-soft); border-radius: 12px; background: var(--paper); color: var(--ink-900); font-size: 13px; font-weight: 700; text-align: left; cursor: pointer; }
.me__tripsmeta { display: inline-flex; align-items: center; gap: 6px; color: var(--mini-primary-deep); }
.me__tripsmeta b { font-size: 14px; }
.me__hint { margin: -2px 0 8px; color: var(--text-3); font-size: 12px; line-height: 1.6; }
.me__badges { display: flex; flex-wrap: wrap; gap: 7px; margin-bottom: 8px; }
.me__badge { display: inline-flex; align-items: center; gap: 4px; min-height: 44px; padding: 5px 11px; border: 1px solid var(--line-strong); border-radius: 999px; background: var(--paper-2); color: var(--text-3); font-size: 11.5px; font-weight: 700; white-space: nowrap; cursor: pointer; }
.me__badge--on { border-color: var(--mini-primary); background: var(--mini-primary-soft); color: var(--mini-primary-deep); }
.me__recent { margin: 0; padding: 0; list-style: none; border-top: 1px solid var(--line-soft); }
.me__recentitem { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 44px; padding: 8px 0; border-bottom: 1px solid var(--line-soft); }
.me__recentitem:last-child { border-bottom: 0; }
.me__recentname { flex: 1; min-width: 0; overflow: hidden; color: var(--text); font-size: 13px; font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.me__recentitem small { flex: none; color: var(--text-3); font-size: 11px; }
.me__prefs { border-top: 1px solid var(--line-soft); }
.pref { display: flex; flex-direction: column; gap: 8px; min-height: 56px; padding: 11px 0; border-bottom: 1px solid var(--line-soft); }
.pref > span { display: flex; min-width: 0; flex-direction: column; gap: 2px; }
.pref b { color: var(--text); font-size: 14px; font-weight: 600; }
.pref small { color: var(--text-3); font-size: 11.5px; line-height: 1.55; }
.pref__options { display: flex; flex-wrap: wrap; gap: 7px; }
.chip { min-width: 44px; min-height: 44px; padding: 8px 13px; border: 1px solid var(--line-strong); border-radius: 999px; background: var(--surface); color: var(--text-2); font-size: 12px; font-weight: 600; cursor: pointer; }
.chip--on { border-color: var(--mini-primary); background: var(--mini-primary-soft); color: var(--mini-primary-deep); }
.me__inlinehint { min-height: 20px; color: var(--mini-primary-deep); font-size: 11.5px; }
.me__textbtn { min-height: 44px; padding: 0 4px; border: 0; background: transparent; color: var(--cinnabar-deep); font-size: 13px; font-weight: 650; cursor: pointer; }
.accountrow { display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%; min-height: 48px; padding: 8px 0; border: 0; border-bottom: 1px solid var(--line-soft); background: transparent; color: var(--text); font-size: 13px; text-align: left; }
.accountrow:last-of-type { border-bottom: 0; }
.accountrow--button { cursor: pointer; }
.accountrow--switch { gap: 12px; }
.me__memorynote { margin: -2px 0 6px; padding-left: 4px; color: var(--text-3); font-size: 11px; line-height: 1.55; }
.accountrow small { max-width: 58%; color: var(--text-3); font-size: 11px; line-height: 1.5; text-align: right; }
.accountrow--danger span { color: var(--cinnabar-deep); }
.me__guestmode { margin-bottom: 6px; color: var(--text-2); font-size: 13px; }
@media (max-width: 359px) {
  .me__summary--guest { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .me__summarylogin { grid-column: 1 / -1; justify-self: start; }
}
</style>
