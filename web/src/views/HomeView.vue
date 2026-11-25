<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '@/api/client'
import type { Itinerary } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { useLocaleStore } from '@/stores/locale'
import KarstScene from '@/components/KarstScene.vue'
import LangSwitch from '@/components/LangSwitch.vue'
import TrustBadge from '@/components/TrustBadge.vue'
import Icon from '@/components/Icon.vue'

const router = useRouter()
const auth = useAuthStore()
const localeStore = useLocaleStore()

const text = ref('')
const rhythm = ref<'relaxed' | 'intensive'>('relaxed')
const quotaLeft = computed(() => Math.max(0, 2 - api.anonQuotaUsed()))
const sample = ref<Itinerary | null>(null)
const recent = ref<Itinerary[]>([])

onMounted(() => {
  sample.value = api.sampleItinerary()
  recent.value = api.listMyItineraries().filter(i => i.share_token !== 'demo-sample').slice(0, 4)
})

const examples = computed(() => [0, 1, 2].map(i => i18nExample(i)))
function i18nExample(i: number): string {
  const packs: Record<string, string[]> = {
    'zh-CN': ['两天一晚，带老人，不吃辣，预算三百', '一个人，明天出发，想看山水，休闲一点', '从桂林北站出发，两天，必须去如意峰'],
    en: ['Two days one night, with elderly, no spicy, budget 300', 'Solo, starting tomorrow, nature views, relaxed pace', 'From Guilin North Station, two days, must visit Ruyi Peak'],
    'vi-VN': ['Hai ngày một đêm, có người già, không ăn cay, ngân sách 300', 'Một mình, đi ngày mai, thích phong cảnh, thư giãn', 'Từ Ga Quế Lâm Bắc, hai ngày, nhất định đi Đỉnh Như Ý'],
    'th-TH': ['สองวันหนึ่งคืน มีผู้สูงอายุ ไม่กินเผ็ด งบ 300', 'คนเดียว เริ่มพรุ่งนี้ ชอบธรรมชาติ แบบสบายๆ', 'จากสถานีกุ้ยหลินเหนือ สองวัน ต้องไปยอดเขาหรูอี้']
  }
  return packs[localeStore.locale]?.[i] ?? packs.en[i]
}

function start() {
  const payload = { text: text.value.trim(), rhythm: rhythm.value }
  sessionStorage.setItem('zhiyou.pendingInput', JSON.stringify(payload))
  const conv = api.createConversation(localeStore.locale)
  router.push(`/chat/${conv.id}`)
}
function useExample(i: number) {
  text.value = i18nExample(i)
}
function stopName(s: { name_zh: string; name_en: string; name_vi: string }) {
  if (localeStore.locale === 'zh-CN') return s.name_zh
  if (localeStore.locale === 'vi-VN') return s.name_vi || s.name_en
  return s.name_en || s.name_zh
}
const sampleStops = computed(() => sample.value?.plan_json.days.flatMap(d => d.stops).slice(0, 5) ?? [])
const sampleCost = computed(() => sample.value?.plan_json.days.reduce((s, d) => s + d.cost_cny, 0) ?? 0)
</script>

<template>
  <div class="home">
    <!-- 喀斯特山水开场 -->
    <header class="home__hero">
      <KarstScene class="home__scene" />
      <div class="home__herocontent">
        <div class="home__brandrow">
          <span class="seal seal--lg home__seal">智游</span>
          <div class="home__brand">
            <b>{{ $t('app.name') }}</b>
            <span>{{ $t('home.heroKicker') }}</span>
          </div>
          <div class="home__authbtns">
            <button v-if="!auth.isLoggedIn" class="home__login" @click="router.push('/login')">{{ $t('home.loginCta') }}</button>
            <button v-else class="home__login" @click="router.push('/me')">{{ auth.user?.display_name }}</button>
          </div>
        </div>
        <LangSwitch dark class="home__lang" />
        <h1 class="home__title" v-html="$t('home.heroTitle').replace('\n', '<br>')"></h1>
        <p class="home__sub">{{ $t('home.heroSub') }}</p>
      </div>
    </header>

    <!-- 输入舱 -->
    <section class="home__input card anim-fade-up">
      <textarea
        v-model="text"
        class="home__textarea"
        rows="2"
        :placeholder="$t('home.inputPlaceholder')"
        @keydown.enter.exact.prevent="start"
      />
      <div class="home__examples">
        <button v-for="(ex, i) in examples" :key="i" class="home__example" @click="useExample(i)">{{ ex }}</button>
      </div>
      <div class="home__controls">
        <div class="home__rhythm" role="radiogroup">
          <button class="home__rbtn" :class="{ 'home__rbtn--on': rhythm === 'relaxed' }" @click="rhythm = 'relaxed'">{{ $t('home.relaxed') }}</button>
          <button class="home__rbtn" :class="{ 'home__rbtn--on': rhythm === 'intensive' }" @click="rhythm = 'intensive'">{{ $t('home.intensive') }}</button>
        </div>
        <button class="btn btn--primary home__go" :disabled="!text.trim()" @click="start">
          <Icon name="spark" :size="16" />
          {{ auth.isLoggedIn ? $t('home.startCta') : $t('home.tryAnon') }}
        </button>
      </div>
      <div v-if="!auth.isLoggedIn" class="home__quota">
        <Icon name="user" :size="12" />
        {{ quotaLeft > 0 ? $t('home.tryAnonDesc', { n: quotaLeft }) : $t('home.tryAnonQuota0') }}
        <span class="home__guesthint">{{ $t('home.guestHint') }}</span>
      </div>
    </section>

    <!-- 示例行程 -->
    <section class="home__section">
      <div class="section-head">
        <span class="section-head__zh">{{ $t('home.sample') }}</span>
        <span class="section-head__sub">NO LOGIN</span>
      </div>
      <button v-if="sample" class="home__sample card card--hover" @click="router.push('/share/demo-sample')">
        <div class="home__samplehead">
          <TrustBadge :status="sample.status" />
          <span class="home__samplecost num">¥{{ sampleCost }}</span>
        </div>
        <div class="home__samplepath">
          <template v-for="(s, i) in sampleStops" :key="s.poi_id">
            <span class="home__samplestop">{{ stopName(s) }}</span>
            <Icon v-if="i < sampleStops.length - 1" name="chevron" :size="11" class="home__samplearrow" />
          </template>
        </div>
        <div class="home__samplefoot">
          <span>{{ $t('itinerary.day', { n: sample.plan_json.days.length }) }} · {{ $t('itinerary.stops', { n: sample.plan_json.days.reduce((n, d) => n + d.stops.length, 0) }) }}</span>
          <span class="home__samplecta">{{ $t('chat.viewItinerary') }} <Icon name="arrow" :size="12" /></span>
        </div>
      </button>
    </section>

    <!-- 三个承诺 -->
    <section class="home__section">
      <div class="home__feats anim-stagger">
        <div class="home__feat">
          <span class="seal home__featseal">据</span>
          <div><b>{{ $t('home.featTrust') }}</b><p>{{ $t('home.featTrustDesc') }}</p></div>
        </div>
        <div class="home__feat">
          <span class="seal home__featseal">排</span>
          <div><b>{{ $t('home.featReplan') }}</b><p>{{ $t('home.featReplanDesc') }}</p></div>
        </div>
        <div class="home__feat">
          <span class="seal home__featseal">离</span>
          <div><b>{{ $t('home.featOffline') }}</b><p>{{ $t('home.featOfflineDesc') }}</p></div>
        </div>
      </div>
    </section>

    <!-- 我的行程 -->
    <section v-if="recent.length" class="home__section">
      <div class="section-head">
        <span class="section-head__zh">{{ $t('home.recent') }}</span>
      </div>
      <div class="home__recent anim-stagger">
        <button v-for="it in recent" :key="it.id" class="home__recentitem card card--hover" @click="router.push(`/itinerary/${it.id}`)">
          <div class="home__recentmain">
            <b>{{ it.title }}</b>
            <span class="num">{{ it.created_at.slice(0, 10) }} · v{{ it.version }}</span>
          </div>
          <TrustBadge :status="it.status" />
        </button>
      </div>
    </section>

    <p class="demo-note" v-html="$t('app.demoNote')"></p>
  </div>
</template>

<style scoped>
.home { padding-bottom: 20px; }
.home__hero { position: relative; min-height: 380px; overflow: hidden; background: var(--ink-900); padding-bottom: 34px; }
.home__scene { position: absolute; inset: 0; }
.home__herocontent { position: relative; z-index: 2; padding: 16px 16px 0; display: flex; flex-direction: column; min-height: 380px; max-width: 640px; margin: 0 auto; width: 100%; }
.home__brandrow { display: flex; align-items: center; gap: 10px; }
.home__seal { animation: seal-stamp 0.7s var(--ease-spring) both; flex: none; }
.home__brand { flex: 1; min-width: 0; display: flex; flex-direction: column; color: var(--text-inverse); }
.home__brand b { font-family: var(--font-display); font-size: 17px; font-weight: 900; letter-spacing: 0.02em; line-height: 1.3; }
.home__brand span { font-size: 9.5px; opacity: 0.72; letter-spacing: 0.03em; line-height: 1.4; }
.home__login {
  border: 1px solid rgba(255, 255, 255, 0.28);
  background: rgba(255, 255, 255, 0.08);
  color: var(--text-inverse);
  border-radius: 999px; padding: 6px 11px;
  font-size: 11px; font-weight: 700; cursor: pointer;
  transition: background var(--dur-fast);
  flex: none; max-width: 110px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.home__login:hover { background: rgba(255, 255, 255, 0.16); }
.home__lang { margin-top: 12px; }
.home__title {
  margin-top: auto;
  color: #f6f2e9;
  font-size: clamp(23px, 6.4vw, 30px); font-weight: 900;
  line-height: 1.32;
  text-shadow: 0 2px 18px rgba(6, 32, 29, 0.6);
  animation: fade-up 0.7s var(--ease-out) 0.15s both;
}
.home__sub { color: rgba(243, 239, 228, 0.82); font-size: 12px; margin: 8px 0 0; max-width: 420px; animation: fade-up 0.7s var(--ease-out) 0.3s both; }
.home__input { margin: -14px auto 0; position: relative; z-index: 3; padding: 14px; box-shadow: var(--shadow-2); width: min(560px, calc(100% - 28px)); }
.home__textarea { width: 100%; border: none; outline: none; resize: none; font-size: 15px; font-family: inherit; background: transparent; color: var(--text); line-height: 1.6; }
.home__textarea::placeholder { color: var(--text-3); }
.home__examples { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 12px; }
.home__example {
  border: 1px dashed var(--jade-300); background: var(--jade-050);
  color: var(--jade-700); border-radius: 999px;
  padding: 4px 11px; font-size: 11.5px; cursor: pointer;
  transition: all var(--dur-fast);
}
.home__example:hover { background: var(--jade-100); border-style: solid; }
.home__controls { display: flex; flex-direction: column; gap: 10px; }
.home__rhythm { display: flex; gap: 6px; }
.home__rbtn {
  flex: 1; border: 1.5px solid var(--line); background: var(--surface);
  border-radius: 10px; padding: 7px 8px;
  font-size: 12px; font-weight: 700; color: var(--text-2); cursor: pointer;
  transition: all var(--dur-fast);
}
.home__rbtn--on { border-color: var(--jade-500); background: var(--jade-100); color: var(--jade-700); }
.home__go { width: 100%; font-size: 15.5px; padding: 13px; }
.home__quota { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-top: 10px; font-size: 11.5px; color: var(--amber-deep); font-weight: 600; }
.home__guesthint { color: var(--text-3); font-weight: 400; }
.home__section { padding: 0 14px; max-width: 588px; margin: 0 auto; }
.home__sample { width: 100%; text-align: left; padding: 13px 14px; cursor: pointer; border: 1px solid var(--line-soft); }
.home__samplehead { display: flex; justify-content: space-between; align-items: center; margin-bottom: 9px; }
.home__samplecost { font-weight: 800; color: var(--gold); font-size: 15px; }
.home__samplepath { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; }
.home__samplestop { font-size: 13px; font-weight: 700; color: var(--ink-800); }
.home__samplearrow { color: var(--jade-400); }
.home__samplefoot { display: flex; justify-content: space-between; align-items: center; margin-top: 10px; font-size: 11.5px; color: var(--text-3); }
.home__samplecta { display: inline-flex; align-items: center; gap: 4px; color: var(--jade-600); font-weight: 700; }
.home__feats { display: flex; flex-direction: column; gap: 10px; }
.home__feat { display: flex; gap: 12px; align-items: flex-start; background: var(--surface); border: 1px solid var(--line-soft); border-radius: var(--r-md); padding: 13px 14px; }
.home__featseal { flex: none; margin-top: 2px; }
.home__feat b { font-size: 14.5px; color: var(--ink-900); display: block; margin-bottom: 2px; }
.home__feat p { font-size: 12px; color: var(--text-2); line-height: 1.6; }
.home__recent { display: flex; flex-direction: column; gap: 8px; }
.home__recentitem { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 11px 14px; cursor: pointer; width: 100%; text-align: left; }
.home__recentmain { display: flex; flex-direction: column; min-width: 0; }
.home__recentmain b { font-size: 13.5px; color: var(--ink-900); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.home__recentmain span { font-size: 11px; color: var(--text-3); }
</style>