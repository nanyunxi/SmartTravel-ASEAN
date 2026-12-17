<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api, USE_HTTP } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import Icon from '@/components/Icon.vue'
import LangSwitch from '@/components/LangSwitch.vue'
import DestinationCard from '@/components/DestinationCard.vue'
import CitySearchPanel, { type SearchCity } from '@/components/CitySearchPanel.vue'
import GlobalSearchPanel from '@/components/GlobalSearchPanel.vue'
import { searchGlobal, hitPath, type GlobalSearchHit } from '@/utils/globalSearch'
import { destinations as destinationData } from '@/data/destinations'
import { scenicByCity, summarizeScenic } from '@/data/scenic'
import heroWebp from '@/assets/images/home/guangxi-hero-1600.webp'
import bannerWebp from '@/assets/images/home/banner-guangxi-full-1600.webp'

const router = useRouter()
const { t, locale } = useI18n()
/* 徽标随运行模式切换：真实后端模式不能再显示"前端演示模式"（BUG-06） */
const modeNote = computed(() => t(USE_HTTP ? 'app.liveNote' : 'app.demoNote'))
const auth = useAuthStore()
const text = ref('')
const showCitySearch = ref(false)
let afterSearchClose: (() => void) | null = null
const rhythm = ref<'relaxed' | 'intensive'>(api.memoryPrefs()?.rhythm ?? 'relaxed')
const recommendationTags: Record<string, 'hot' | 'new'> = {
  guilin: 'hot',
  nanning: 'hot',
  liuzhou: 'hot',
  beihai: 'new',
  fangchenggang: 'new',
  qinzhou: 'hot',
  guigang: 'hot',
  yulin: 'new'
}
const recommendationKeys = Object.keys(recommendationTags)

const copies = {
  'zh-CN': {
    categories: ['景点', '线路', '文化', '住宿', '美食'],
    plan: '开始规划',
    service: [['事实可溯源', '出处可核对'], ['四语界面', '随时切换'], ['离线可查看', '行程存本机'], ['中文对照卡', '司机前台可用']]
  },
  en: {
    categories: ['Sights', 'Routes', 'Culture', 'Stays', 'Food'],
    plan: 'Start planning',
    service: [['Sourced facts', 'Check evidence'], ['4 languages', 'Switch anytime'], ['Offline access', 'Saved locally'], ['Chinese card', 'For drivers']]
  },
  'vi-VN': {
    categories: ['Tham quan', 'Tuyến', 'Văn hóa', 'Ở lại', 'Ẩm thực'],
    plan: 'Bắt đầu',
    service: [['Có nguồn', 'Đối chiếu'], ['4 ngôn ngữ', 'Đổi ngay'], ['Ngoại tuyến', 'Trên máy'], ['Thẻ tiếng Trung', 'Cho tài xế']]
  },
  'th-TH': {
    categories: ['จุดชม', 'เส้นทาง', 'วัฒนธรรม', 'ที่พัก', 'อาหาร'],
    plan: 'เริ่มแผน',
    service: [['มีที่มา', 'ตรวจสอบ'], ['4 ภาษา', 'สลับได้'], ['ออฟไลน์', 'ในเครื่อง'], ['การ์ดจีน', 'ให้คนขับ']]
  }
} as const

/* 五个入口的结构化参数（替代原先「一句自然语言 prompt」）：
   - sights / culture / lodging / food → 走后端推荐分支，**不进排程**；
   - route → 先问城市的排程入口。
   城市留空 = 不限定（后端按出发地所在城市兜底），避免写死「桂林」把范围收窄。
   文案 key 仍在语言包里（i18n），这里只保留结构，不放中/英字面量。 */
const ENTRY_ACTIONS = [
  { scope: 'sights', intent: 'recommend' },
  { scope: 'route', intent: 'itinerary_plan' },
  { scope: 'culture', intent: 'recommend' },
  { scope: 'lodging', intent: 'recommend' },
  { scope: 'food', intent: 'recommend' }
] as const
const copy = computed(() => copies[auth.locale] ?? copies.en)
const allDestinations = computed(() => destinationData.map(destination => ({
  ...destination,
  name: t(`dest.${destination.key}.name`),
  summary: summarizeScenic(scenicByCity[destination.key] ?? [])
})))
const destinations = computed(() => allDestinations.value.filter(destination => ['guilin', 'nanning', 'liuzhou'].includes(destination.key)))

function normalizeSearch(value: string) {
  return value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase().trim()
}

const searchCities = computed<SearchCity[]>(() => {
  const query = normalizeSearch(text.value)
  if (!query) {
    return recommendationKeys.map(key => {
      const destination = allDestinations.value.find(item => item.key === key)!
      return { key, name: destination.name, tag: recommendationTags[key] }
    })
  }
  return allDestinations.value
    .filter(destination => normalizeSearch(destination.name).includes(query))
    .map((destination, index) => ({
      key: destination.key,
      name: destination.name,
      tag: index < 3 ? 'hot' : 'new'
    }))
})

const icons: Record<string, string> = {
  sights: 'M12 21s6-5.2 6-11a6 6 0 1 0-12 0c0 5.8 6 11 6 11Zm0-8.5a2.5 2.5 0 1 1 0-5 2.5 2.5 0 0 1 0 5Z',
  routes: 'M5 4a2 2 0 1 0 0 4 2 2 0 0 0 0-4Zm14 12a2 2 0 1 0 0 4 2 2 0 0 0 0-4ZM7 6h7a4 4 0 0 1 0 8H9a4 4 0 0 0 0 8h8',
  culture: 'M3 9h18M5 9v10m5-10v10m4-10v10m5-10v10M3 20h18M4 6h16l-8-4-8 4Z',
  stays: 'M4 20V5h16v15M8 20v-6h8v6M8 9h2m4 0h2M2 20h20',
  food: 'M4 11h16a8 8 0 0 1-16 0Zm4-7v5m4-5v5m4-5v5M7 21h10',
  source: 'M12 3 4 6v6c0 5 3.4 9.4 8 11 4.6-1.6 8-6 8-11V6l-8-3Zm-4 9 2.5 2.5L16 8',
  languages: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20ZM2 12h20M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10Z',
  offline: 'M4 16a4 4 0 0 1 1-7.9A6 6 0 0 1 16.5 7 4.5 4.5 0 0 1 18 16H4Zm4 4 4-4 4 4',
  card: 'M5 3h14v18H5V3Zm3 5h8M8 12h8M8 16h5'
}
const categoryIcons = ['sights', 'routes', 'culture', 'stays', 'food']
const serviceIcons = ['source', 'languages', 'offline', 'card']

/* 所有 AI 入口统一：跳转到独立 AI 对话页（/chat/new）。
   预置输入与节奏通过 sessionStorage 传给 ChatView，由它作为首条消息发送。
   首页各按钮（开始规划 / 立即出发 / 分类 / 搜索提交）与悬浮球（AssistantFab）
   一律走页面跳转，进入同一个对话界面。 */
async function goChat(payload: string, nextRhythm: 'relaxed' | 'intensive' = rhythm.value, action?: { intent?: string; scope?: string; city?: string }) {
  /* 游客身份需先取令牌，否则对话页首条消息会 GUEST_INVALID 回滚 */
  if (!auth.isLoggedIn && !api.hasGuestToken()) {
    await api.guestSession().catch(() => { /* 失败交由发送链路统一提示 */ })
  }
  /* action 是可选字段：老路径（空对象）与 ChatView 的既有解析完全兼容 */
  sessionStorage.setItem('zhiyou.pendingInput', JSON.stringify({ text: payload, rhythm: nextRhythm, ...(action ? { action } : {}) }))
  await router.push('/chat/new')
}

function openAssistant(preset = '', _event?: MouseEvent) {
  void goChat(preset || text.value.trim())
}

/* 五个入口：传结构化 action，不再靠「一句自然语言」碰运气判意图 */
function openEntry(index: number) {
  const a = ENTRY_ACTIONS[index]
  void goChat('', rhythm.value, { intent: a.intent, scope: a.scope })
}

/* 度假 / 特种兵：记下节奏后进入对话页（无正文，由 ChatView 显示引导） */
function pickRhythm(value: 'relaxed' | 'intensive') {
  rhythm.value = value
  void goChat('', value)
}

function openCitySearch() {
  if (showCitySearch.value) return
  if (!window.history.state?.citySearch) {
    window.history.pushState({ ...window.history.state, citySearch: true }, '')
  }
  showCitySearch.value = true
}

function closeCitySearch(after?: () => void) {
  if (!showCitySearch.value) {
    after?.()
    return
  }
  afterSearchClose = after ?? null
  if (window.history.state?.citySearch) {
    window.history.back()
    return
  }
  showCitySearch.value = false
  const callback = afterSearchClose
  afterSearchClose = null
  callback?.()
}

function onSearchPopState() {
  if (!showCitySearch.value && !afterSearchClose) return
  showCitySearch.value = false
  const callback = afterSearchClose
  afterSearchClose = null
  callback?.()
}

function onSearchKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && showCitySearch.value) closeCitySearch()
}

function selectSearchCity(key: string) {
  closeCitySearch(() => router.push(`/destinations/${key}`))
}

/* 全局搜索（C3）：非空查询走分组结果面板（城市/区县/景区，zh/en/vi/拼音全拼可检索）；
   回车取第一组第一条命中；无命中交给助手。目的地页搜索保持现状不动。 */
const searchGroups = computed(() => searchGlobal(text.value))
const firstSearchHit = computed<GlobalSearchHit | null>(() => {
  const g = searchGroups.value
  return g.cities[0] ?? g.districts[0] ?? g.scenics[0] ?? null
})
function selectSearchHit(hit: GlobalSearchHit) {
  closeCitySearch(() => router.push(hitPath(hit)))
}

function submitSearch() {
  if (!text.value.trim()) {
    openCitySearch()
    return
  }
  if (firstSearchHit.value) {
    selectSearchHit(firstSearchHit.value)
    return
  }
  openAssistant('', undefined)
}

function onSearchInput() {
  if (text.value.trim()) openCitySearch()
}

function searchBarClick(event: MouseEvent) {
  const target = event.target as HTMLElement
  if (target.closest('button')) return
  if (target.closest('input')) {
    if (text.value.trim()) openCitySearch()
    return
  }
  openCitySearch()
}

onMounted(() => {
  window.addEventListener('popstate', onSearchPopState)
  window.addEventListener('keydown', onSearchKeydown)
})
onBeforeUnmount(() => {
  window.removeEventListener('popstate', onSearchPopState)
  window.removeEventListener('keydown', onSearchKeydown)
})
</script>

<template>
  <div class="home">
    <header class="home__hero home__reveal" style="--delay: 0ms">
      <picture class="home__heroimage">
        <source type="image/webp" :srcset="heroWebp" />
        <img :src="heroWebp" :alt="t('home.heroAlt')" width="1600" height="900" fetchpriority="high" decoding="async">
      </picture>
      <div class="home__heroshade" aria-hidden="true"></div>
      <LangSwitch sheet class="home__langswitch" />
    </header>

    <main class="home__body">
      <div class="home__searchwrap">
        <form class="home__search home__reveal" style="--delay: 60ms" role="search" @submit.prevent="submitSearch" @click="searchBarClick">
          <Icon name="search" :size="19" class="home__searchicon" />
          <input v-model="text" class="home__searchinput" type="search" name="destination" :placeholder="t('home.inputPlaceholder')" :aria-label="t('home.inputPlaceholder')" enterkeyhint="search" autocomplete="off" @input="onSearchInput">
          <button type="button" class="home__searchbtn" @click.stop="openCitySearch">{{ t('common.search') }}</button>
        </form>
        <Transition name="city-search">
          <!-- 空查询：热门推荐（原有行为）；非空：全局分组结果（城市/区县/景区） -->
          <CitySearchPanel v-if="showCitySearch && !text.trim()" :query="text" :items="searchCities" @select="selectSearchCity" @close="closeCitySearch()" />
          <GlobalSearchPanel v-else-if="showCitySearch" :query="text" @select="selectSearchHit" @close="closeCitySearch()" />
        </Transition>
      </div>

      <nav class="home__entries home__reveal" style="--delay: 120ms" :aria-label="t('nav.label')">
        <button v-for="(label, index) in copy.categories" :key="label" type="button" class="home__entry" @click="openEntry(index)">
          <span class="home__entryicon">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="icons[categoryIcons[index]]" /></svg>
          </span>
          <span class="home__entrylabel">{{ label }}</span>
        </button>
      </nav>

      <section class="home__bannerblock home__reveal" style="--delay: 180ms" aria-labelledby="home-guangxi-title">
        <div class="home__banner">
          <picture class="home__bannerimage">
            <source type="image/webp" :srcset="bannerWebp" />
            <img :src="bannerWebp" :alt="t('home.bannerAlt')" width="1600" height="809" decoding="async">
          </picture>
          <div class="home__bannercopy">
            <div class="home__bannertext">
              <h2 id="home-guangxi-title" :class="{ 'home__bannertitle--th': locale === 'th-TH' }">{{ t('home.bannerTitle') }}</h2>
              <p>{{ t('home.bannerSub') }}</p>
            </div>
            <button type="button" class="home__depart" @click="openAssistant('', $event)">
              <span>{{ t('home.depart') }}</span>
              <span class="home__departarrow"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14m-5-5 5 5-5 5" /></svg></span>
            </button>
          </div>
        </div>
      </section>

      <section class="home__rhythmsection home__reveal" style="--delay: 240ms" aria-labelledby="home-rhythm-question">
        <div class="home__rhythmintro">
          <h2 id="home-rhythm-question">{{ t('home.rhythmQuestion') }}</h2>
          <p>{{ t('home.rhythmHint') }}</p>
        </div>
        <div class="home__rhythmrow">
          <div class="home__rhythm" role="radiogroup" aria-labelledby="home-rhythm-question">
            <button type="button" class="home__rbtn" :class="{ 'home__rbtn--on': rhythm === 'relaxed' }" role="radio" :aria-checked="rhythm === 'relaxed'" @click="pickRhythm('relaxed')">{{ t('home.relaxedShort') }}</button>
            <button type="button" class="home__rbtn" :class="{ 'home__rbtn--on': rhythm === 'intensive' }" role="radio" :aria-checked="rhythm === 'intensive'" @click="pickRhythm('intensive')">{{ t('home.intensiveShort') }}</button>
          </div>
          <button type="button" class="btn btn--primary home__plan" @click="openAssistant('', $event)">{{ copy.plan }}</button>
        </div>
      </section>

      <section class="home__destinations home__reveal" style="--delay: 300ms" aria-labelledby="home-destinations-title">
        <div class="home__sectionhead">
          <h2 id="home-destinations-title">{{ t('home.destinationsTitle') }}</h2>
          <button type="button" class="home__more" @click="router.push('/destinations')">{{ t('common.more') }} ›</button>
        </div>
        <div class="home__destinationgrid">
          <DestinationCard
            v-for="destination in destinations"
            :key="destination.key"
            :city-key="destination.key"
            :name="destination.name"
            :level="destination.summary.level"
            :category="destination.summary.category"
            :jpg="destination.heroPhoto?.jpg"
            :webp="destination.heroPhoto?.webp"
            @select="router.push(`/destinations/${destination.key}`)"
          />
        </div>
      </section>

      <section class="home__service home__reveal" style="--delay: 360ms" :aria-label="t('home.featTrust')">
        <div v-for="(item, index) in copy.service" :key="item[0]" class="home__serviceitem">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="icons[serviceIcons[index]]" /></svg>
          <b>{{ item[0] }}</b>
          <span>{{ item[1] }}</span>
        </div>
      </section>

      <p class="demo-note" v-html="modeNote"></p>
    </main>
  </div>
</template>

<style scoped>
.home {
  --search-top: clamp(200px, calc(100vw / 1.7), 306px);
  min-height: 100vh;
  padding-bottom: calc(var(--tabbar-h) + 72px + env(safe-area-inset-bottom));
  overflow-x: clip;
  background: var(--mini-bg);
}
.home__reveal { animation: home-enter var(--mini-dur-med) var(--mini-ease-out) both; animation-delay: var(--delay, 0ms); }
@keyframes home-enter {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: translateY(0); }
}
.home__hero {
  position: relative;
  width: 100%;
  height: calc(var(--search-top) + env(safe-area-inset-top));
  margin-top: calc(-1 * env(safe-area-inset-top));
  padding-top: env(safe-area-inset-top);
  overflow: hidden;
  background: var(--mini-primary-soft);
}
.home__heroimage { position: absolute; inset: 0; }
.home__heroimage img { display: block; width: 100%; height: 100%; object-fit: cover; object-position: center; }
.home__heroshade { position: absolute; inset: 0; background: linear-gradient(to bottom, rgba(245, 247, 251, 0) 74%, var(--mini-bg) 100%); pointer-events: none; }
.home__langswitch { position: absolute; z-index: 2; top: calc(12px + env(safe-area-inset-top)); right: 12px; }
.home__body { max-width: var(--app-max); margin: 0 auto; padding: 0 16px; }
.home__searchwrap { position: relative; z-index: 3; margin: -24px 0 0; }
.home__search {
  position: relative;
  display: flex; align-items: center;
  width: 100%; height: 52px;
  padding: 5px;
  border: 1px solid var(--mini-line);
  border-radius: 14px;
  background: var(--mini-surface);
  box-shadow: var(--mini-shadow-1);
}
.home__search:focus-within { border-color: var(--mini-primary); box-shadow: 0 0 0 3px var(--mini-primary-soft), var(--mini-shadow-1); }
.home__searchicon { flex: none; margin-left: 12px; color: var(--mini-text-2); }
.home__searchinput { flex: 1; min-width: 0; height: 40px; padding: 0 10px; border: 0; outline: 0; background: transparent; color: var(--mini-text); font: inherit; font-size: 14px; appearance: none; }
.home__searchinput::-webkit-search-cancel-button { appearance: none; }
.home__searchinput::placeholder { color: var(--mini-text-2); opacity: 1; }
.home__searchbtn { position: relative; flex: none; height: 40px; min-width: 68px; padding: 0 16px; border: 0; border-radius: 10px; background: var(--mini-primary); color: #ffffff; font-size: 13px; font-weight: 700; cursor: pointer; }
.home__searchbtn::after { content: ''; position: absolute; inset: -2px; }
.home__entries { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 4px; margin-top: 16px; }
.home__entry { min-width: 0; min-height: 82px; padding: 0 2px; border: 0; background: transparent; color: var(--mini-text); cursor: pointer; }
.home__entryicon { width: 52px; height: 52px; margin: 0 auto; display: grid; place-items: center; border-radius: 50%; background: var(--mini-surface); box-shadow: var(--mini-shadow-1); transition: transform var(--mini-dur-fast) var(--mini-ease-out), background var(--mini-dur-fast); }
.home__entryicon svg { width: 23px; height: 23px; }
.home__entry:nth-child(1) .home__entryicon { color: var(--mini-primary); background: var(--mini-primary-soft); }
.home__entry:nth-child(2) .home__entryicon { color: var(--mini-orange); background: var(--mini-primary-soft); }
.home__entry:nth-child(3) .home__entryicon { color: var(--mini-purple); background: var(--mini-primary-soft); }
.home__entry:nth-child(4) .home__entryicon { color: var(--mini-teal); background: var(--mini-primary-soft); }
.home__entry:nth-child(5) .home__entryicon { color: var(--mini-coral); background: var(--mini-primary-soft); }
.home__entrylabel { display: block; margin-top: 7px; font-size: 12px; line-height: 1.4; white-space: nowrap; }
.home__bannerblock { margin: 18px 0 0; }
.home__banner { position: relative; width: 100%; aspect-ratio: 1600 / 809; border-radius: var(--mini-radius-md); overflow: hidden; background: transparent; }
.home__bannerimage { position: absolute; inset: 0; display: block; width: 100%; height: 100%; }
.home__bannerimage img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; object-position: center; display: block; background: transparent; }
.home__bannershade { display: none; }
.home__bannercopy { position: absolute; z-index: 1; top: 0; left: 0; display: flex; flex-direction: column; align-items: flex-start; gap: 0; width: 100%; padding: 18px; background: transparent; color: #ffffff; }
.home__bannertext { display: block; min-width: 0; max-width: 100%; }
.home__bannercopy h2 { display: -webkit-box; overflow: hidden; max-width: 100%; margin: 0; font-size: clamp(26px, 6.9vw, 34px); font-weight: 700; line-height: 1.14; letter-spacing: -0.02em; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.home__bannercopy h2.home__bannertitle--th { font-size: clamp(24px, 6.4vw, 32px); line-height: 1.28; }
.home__bannercopy p { display: -webkit-box; overflow: hidden; max-width: 100%; margin: 4px 0 0; font-size: clamp(14px, 3.7vw, 15px); font-weight: 500; line-height: 1.32; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.home__depart { flex: none; height: 44px; min-height: 44px; max-width: 100%; margin-top: 12px; padding: 0 16px; display: inline-flex; align-items: center; justify-content: center; gap: 6px; border: 0; border-radius: 999px; background: #ffffff; color: var(--mini-primary-deep); font-size: 12.5px; font-weight: 800; white-space: nowrap; cursor: pointer; transition: transform var(--mini-dur-fast) var(--mini-ease-out), opacity var(--mini-dur-fast); }
.home__departarrow { display: inline-flex; align-items: center; }
.home__departarrow svg { width: 16px; height: 16px; }
.home__depart:active { transform: scale(0.97); opacity: 0.9; }
.home__rhythmsection { margin-top: 12px; }
.home__rhythmintro { margin: 0 2px 10px; }
.home__rhythmintro h2 { margin: 0; color: var(--mini-text); font-size: 15px; font-weight: 600; line-height: 1.5; }
.home__rhythmintro p { margin: 4px 0 0; color: var(--mini-text-2); font-size: 13px; font-weight: 400; line-height: 1.5; }
.home__rhythmrow { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
/* 顶部分段控件：胶囊 12px 圆角，两等宽段，段间 2px 内缝，总高 40px，宽度贴合内容区 */
.home__rhythm { display: flex; flex: 1 1 180px; min-width: 0; height: 40px; gap: 2px; padding: 2px; border: 1px solid var(--mini-line); border-radius: 12px; background: var(--mini-surface); }
.home__rbtn { flex: 1; min-width: 0; padding: 0 12px; border: 0; border-radius: 10px; background: transparent; color: var(--mini-text-2); font-size: 12.5px; font-weight: 700; white-space: nowrap; cursor: pointer; }
.home__rbtn--on { background: var(--mini-primary); color: #ffffff; }
.home__plan { flex: none; min-height: 44px; padding: 10px 17px; border-radius: 12px; background: var(--mini-primary); color: #ffffff; box-shadow: none; white-space: nowrap; }
.home__destinations { margin-top: 22px; }
.home__sectionhead { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 10px; }
.home__sectionhead h2 { font-size: 17px; font-weight: 800; color: var(--mini-text); }
.home__more { min-width: 44px; min-height: 44px; padding: 0 2px; border: 0; background: transparent; color: var(--mini-primary); font-size: 12px; white-space: nowrap; cursor: pointer; }
.home__destinationgrid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.home__service { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 4px; margin-top: 20px; padding: 14px 6px; border-radius: var(--mini-radius-md); background: var(--mini-surface); box-shadow: var(--mini-shadow-1); }
.home__serviceitem { min-width: 0; display: flex; flex-direction: column; align-items: center; gap: 3px; padding: 0 3px; text-align: center; color: var(--mini-primary); }
.home__serviceitem svg { width: 20px; height: 20px; margin-bottom: 2px; }
.home__serviceitem b { font-size: 12px; line-height: 1.35; color: var(--mini-text); }
.home__serviceitem span { font-size: 11px; line-height: 1.35; color: var(--mini-text-2); }
.home__sheet { width: 100%; max-width: var(--app-max); margin: 0 auto; padding: 10px 16px calc(20px + env(safe-area-inset-bottom)); background: var(--mini-surface); }
.home__sheethandle { width: 36px; height: 4px; margin: 0 auto 12px; border-radius: 999px; background: var(--mini-line); }
.home__sheettitle { font-size: 16px; font-weight: 800; color: var(--mini-text); text-align: center; }
.home__guide { padding-top: 12px; }
.home__guidebody { margin-top: 10px; color: var(--mini-text-2); font-size: 13px; line-height: 1.65; text-align: center; }
.home__guideactions { display: grid; gap: 10px; margin-top: 18px; }
.home__guideactions .btn--primary { background: var(--mini-primary); color: #ffffff; box-shadow: none; }
.home__guideactions .btn--ghost { border-color: var(--mini-line); color: var(--mini-text); }
.home__entry:active .home__entryicon { transform: scale(0.94); }
.home__rbtn--on:active { background: var(--mini-primary-deep); }
@media (hover: hover) and (pointer: fine) {
  .home__entry:hover .home__entryicon { transform: translateY(-2px); }
  .home__rbtn:hover:not(.home__rbtn--on) { background: var(--mini-primary-soft); color: var(--mini-primary-deep); }
  .home__rbtn--on:hover { background: var(--mini-primary-deep); }
  .home__searchbtn:hover { background: var(--mini-primary-deep); }
  .home__plan:hover { background: var(--mini-primary-deep); }
  .home__guideactions .btn--primary:hover { background: var(--mini-primary-deep); }
  .home__depart:hover { opacity: 0.92; }
  .home__more:hover { color: var(--mini-primary-deep); }
}
@media (min-width: 480px) {
  :global(html[lang='th-TH'] .home__bannerblock) { margin-top: 6px; }
  :global(html[lang='th-TH'] .home__rhythmintro h2) { line-height: 1.2; }
  :global(html[lang='th-TH'] .home__rhythmintro p) { margin-top: 2px; line-height: 1.3; }
}
@media (max-width: 359px) {
  .home__body { padding-inline: 12px; }
  .home__bannerblock { width: calc(100% + 24px); margin-left: -12px; }
  .home__entries { gap: 0; }
  .home__entry { padding-inline: 0; }
  .home__entrylabel { font-size: 11.5px; }
  .home__rhythmrow { align-items: stretch; }
  .home__rhythm { flex-basis: 100%; }
  .home__plan { width: 100%; }
}
</style>
