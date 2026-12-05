<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted, nextTick, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import html2canvas from 'html2canvas'
import { api, errCode } from '@/api/client'
import type { Itinerary, Stop } from '@/api/types'
import Icon from '@/components/Icon.vue'

const props = withDefaults(defineProps<{ itinerary?: Itinerary | null; embedded?: boolean }>(), { itinerary: null, embedded: false })
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const it = ref<Itinerary | null>(props.itinerary)
const loading = ref(false)
const error = ref<string | null>(null)
const idx = ref(0)
const scroller = ref<HTMLElement | null>(null)
const exportIdx = ref<number | null>(null)
const exportEl = ref<HTMLElement | null>(null)
const exporting = ref(false)

interface FlatStop extends Stop { dayIndex: number }
const flat = computed<FlatStop[]>(() => it.value?.plan_json.days.flatMap(d => d.stops.map(s => ({ ...s, dayIndex: d.day_index }))) ?? [])
const exportStop = computed(() => exportIdx.value != null ? flat.value[exportIdx.value] : null)

watch(() => props.itinerary, v => { if (v) it.value = v })

onMounted(() => {
  if (props.itinerary) return
  // mock 同步返回，不经过加载态（与原先一致）；真实后端 GET /itineraries/{id} 要等网络
  const pending = api.getItinerary(Number(route.params.id))
  if (!(pending instanceof Promise)) {
    try { it.value = pending } catch (e) { error.value = errCode(e) ?? 'INTERNAL' }
    return
  }
  loading.value = true
  void pending
    .then(v => { it.value = v })
    .catch(e => { error.value = errCode(e) ?? 'INTERNAL' })
    .finally(() => { loading.value = false })
})

function go(n: number) {
  idx.value = Math.max(0, Math.min(flat.value.length - 1, n))
  scroller.value?.children[idx.value]?.scrollIntoView({ behavior: 'smooth', inline: 'start', block: 'nearest' })
}
function onScroll() {
  if (!scroller.value) return
  const w = scroller.value.clientWidth
  idx.value = Math.round(scroller.value.scrollLeft / w)
}
function modeText(s: FlatStop): string {
  if (!s.travel) return ''
  const m = s.travel.mode === 'walking' ? '步行' : s.travel.mode === 'transit' ? '公交' : '打车'
  return `从「${s.travel.from_zh}」${m}约 ${s.travel.minutes} 分钟`
}

/* 导出当前卡：1080×1920 竖版 */
async function exportCard() {
  if (exporting.value || !flat.value.length) return
  exporting.value = true
  exportIdx.value = idx.value
  await nextTick()
  try {
    if (!exportEl.value) return
    const canvas = await html2canvas(exportEl.value, { scale: 1, backgroundColor: '#ffffff', logging: false })
    const a = document.createElement('a')
    a.download = `zhiyou-local-card-${exportStop.value?.poi_id ?? idx.value}.png`
    a.href = canvas.toDataURL('image/png')
    a.click()
  } finally {
    exportIdx.value = null
    exporting.value = false
  }
}

/* ---- 朗读（Web Speech API）：把当前中文卡读给司机听 ----
   语言不通时司机听得到中文地址与目的地；不支持的环境按钮置灰并给提示。
   朗读中再点一次停止；朗读中切卡先停，避免两条语音叠加。 */
const ttsSupported = typeof window !== 'undefined' && 'speechSynthesis' in window && 'SpeechSynthesisUtterance' in window
const speaking = ref(false)

function stopSpeak() {
  if (!ttsSupported) return
  window.speechSynthesis.cancel()
  speaking.value = false
}

function speechText(s: FlatStop): string {
  const parts = [`第 ${s.dayIndex} 天，第 ${s.seq} 站`, s.name_zh]
  if (s.address_zh) parts.push(`地址，${s.address_zh}`)
  parts.push(`${s.arrive} 到达`)
  if (s.travel) parts.push(modeText(s))
  return parts.join('。')
}

function toggleSpeak() {
  if (!ttsSupported) return
  const synth = window.speechSynthesis
  if (speaking.value) {
    stopSpeak()
    return
  }
  const s = flat.value[idx.value]
  if (!s) return
  synth.cancel() // 先清队列，保证重复点击不会叠加多条语音
  const u = new SpeechSynthesisUtterance(speechText(s))
  u.lang = 'zh-CN'
  const zhVoice = synth.getVoices().find(v => (v.lang ?? '').toLowerCase().startsWith('zh'))
  if (zhVoice) u.voice = zhVoice
  u.onend = () => { speaking.value = false }
  u.onerror = () => { speaking.value = false }
  speaking.value = true
  synth.speak(u)
}

watch(idx, () => stopSpeak())
onUnmounted(() => stopSpeak())
</script>

<template>
  <div class="lcpage">
  <div class="lc" v-if="it && flat.length">
    <header class="lc__head">
      <div class="lc__title">
        <span class="seal">中</span>
        <div>
          <b>中文对照卡</b>
          <span>给司机 · 前台 · 警察看</span>
        </div>
      </div>
      <button v-if="!embedded" class="lc__exit" @click="router.push(`/itinerary/${it.id}`)">返回行程</button>
    </header>

    <div ref="scroller" class="lc__scroller" @scroll="onScroll">
      <div v-for="(s, i) in flat" :key="`${s.dayIndex}-${s.poi_id}`" class="lc__card">
        <div class="lc__day">第 {{ s.dayIndex }} 天 · 第 {{ s.seq }} 站</div>
        <h2 class="lc__name">{{ s.name_zh }}</h2>
        <div class="lc__addr">{{ s.address_zh || '【待补中文地址】' }}</div>
        <div class="lc__row">
          <div class="lc__cell">
            <span class="lc__k">到达</span>
            <span class="lc__v num">{{ s.arrive }}</span>
          </div>
          <div class="lc__cell">
            <span class="lc__k">门票</span>
            <span class="lc__v num" v-if="s.ticket_known">{{ s.ticket_cny === 0 ? '免费' : s.ticket_cny + ' 元' }}</span>
            <span class="lc__v lc__v--small" v-else>现场确认</span>
          </div>
        </div>
        <div v-if="s.travel" class="lc__from">{{ modeText(s) }}</div>
        <div class="lc__sealmark">智游东盟</div>
      </div>
    </div>

    <footer class="lc__foot">
      <div class="lc__pager">
        <button class="lc__nav" :disabled="idx === 0" aria-label="上一站" @click="go(idx - 1)"><Icon name="back" :size="18" /></button>
        <div class="lc__dots" aria-hidden="true">
          <span v-for="(s, i) in flat" :key="i" class="lc__dot" :class="{ 'lc__dot--on': i === idx }" />
        </div>
        <button class="lc__nav" :disabled="idx === flat.length - 1" aria-label="下一站" @click="go(idx + 1)"><Icon name="chevron" :size="18" /></button>
      </div>
      <div class="lc__actrow">
        <button
          class="lc__speak"
          :class="{ 'lc__speak--on': speaking }"
          :disabled="!ttsSupported"
          :title="ttsSupported ? undefined : t('localcard.ttsUnsupported')"
          @click="toggleSpeak"
        >
          <Icon :name="speaking ? 'stop' : 'speak'" :size="16" />
          {{ speaking ? t('localcard.stopSpeak') : t('localcard.speak') }}
        </button>
        <button class="lc__export" :disabled="exporting" @click="exportCard">
          <Icon name="image" :size="16" /> {{ exporting ? '…' : '导出 1080×1920' }}
        </button>
      </div>
      <div v-if="!ttsSupported" class="lc__ttsnote">{{ t('localcard.ttsUnsupported') }}</div>
    </footer>
    <div class="lc__hint">左右滑动逐站 · {{ idx + 1 }} / {{ flat.length }}</div>

    <!-- 离屏导出模板：固定 1080×1920 -->
    <div v-if="exportStop" ref="exportEl" class="lc__exportcard" aria-hidden="true">
      <div class="lc__expday">第 {{ exportStop.dayIndex }} 天 · 第 {{ exportStop.seq }} 站</div>
      <div class="lc__expname">{{ exportStop.name_zh }}</div>
      <div class="lc__expaddr">{{ exportStop.address_zh || '【待补中文地址】' }}</div>
      <div class="lc__exprow">
        <div class="lc__expcell">
          <span>到达时间</span>
          <b class="num">{{ exportStop.arrive }}</b>
        </div>
        <div class="lc__expcell">
          <span>门票</span>
          <b class="num" v-if="exportStop.ticket_known">{{ exportStop.ticket_cny === 0 ? '免费' : exportStop.ticket_cny + ' 元' }}</b>
          <b v-else>现场确认</b>
        </div>
      </div>
      <div v-if="exportStop.travel" class="lc__expfrom">{{ modeText(exportStop) }}</div>
      <div class="lc__expbrand">
        <span class="lc__expseal">智游东盟</span>
        <span>桂林 — 阳朔 · 中文对照卡 · v{{ it.version }}</span>
      </div>
    </div>
  </div>
  <div v-else-if="loading" class="lc__state">
    <div class="skeleton" style="width: 200px; height: 22px" />
    <div class="skeleton" style="width: 280px; height: 120px; margin-top: 16px" />
  </div>
  <div v-else class="lc__state">
    <p>{{ error ? $t('itinerary.noItinerary') : $t('common.empty') }}</p>
    <button v-if="!embedded" class="btn btn--ghost" @click="router.push('/')">{{ $t('common.back') }}</button>
  </div>
  </div>
</template>

<style scoped>
.lcpage { min-height: 100vh; min-height: 100dvh; }
.lc { min-height: 100vh; min-height: 100dvh; background: #ffffff; display: flex; flex-direction: column; }
.lc__head {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 14px 16px;
  background: var(--ink-900); color: var(--text-inverse);
}
.lc__title { display: flex; align-items: center; gap: 10px; }
.lc__title b { font-family: var(--font-display); font-size: 17px; font-weight: 800; display: block; }
.lc__title span { font-size: 11.5px; opacity: 0.8; }
.lc__exit {
  border: 1px solid rgba(255, 255, 255, 0.3); background: rgba(255, 255, 255, 0.08);
  color: var(--text-inverse); border-radius: 999px; padding: 0 14px; min-height: 44px;
  display: inline-flex; align-items: center;
  font-size: 12.5px; font-weight: 700; cursor: pointer; flex: none;
}
.lc__scroller {
  flex: 1; display: flex; overflow-x: auto;
  scroll-snap-type: x mandatory;
  scrollbar-width: none;
}
.lc__scroller::-webkit-scrollbar { display: none; }
.lc__card {
  flex: 0 0 100%; scroll-snap-align: start;
  padding: 34px 28px 26px;
  display: flex; flex-direction: column;
  position: relative;
}
.lc__day { font-size: 14px; font-weight: 700; color: var(--jade-700); letter-spacing: 0.12em; margin-bottom: 14px; }
.lc__name {
  font-family: var(--font-display);
  font-size: 44px; font-weight: 800; line-height: 1.2;
  color: var(--ink-950); margin-bottom: 12px;
}
.lc__addr { font-size: 19px; color: var(--text-2); line-height: 1.6; margin-bottom: 26px; }
.lc__row { display: flex; gap: 14px; margin-bottom: 22px; }
.lc__cell {
  flex: 1; background: var(--paper); border: 1.5px solid var(--line);
  border-radius: 14px; padding: 12px 16px;
  display: flex; flex-direction: column; gap: 2px;
}
.lc__k { font-size: 13px; color: var(--text-3); font-weight: 600; }
.lc__v { font-size: 30px; font-weight: 800; color: var(--ink-900); }
.lc__v--small { font-size: 19px; }
.lc__from {
  font-size: 19px; font-weight: 700; color: var(--ink-950); line-height: 1.6;
  background: var(--paper);
  box-shadow: inset 0 0 0 1.5px var(--line);
  border-radius: 12px;
  padding: 12px 16px;
}
.lc__sealmark {
  margin-top: auto; align-self: flex-end;
  font-family: var(--font-display);
  color: var(--gold); font-weight: 800; font-size: 14px;
  border: 2px solid var(--gold-bright);
  padding: 4px 8px; border-radius: 6px;
  transform: rotate(-4deg);
  opacity: 0.9;
}
.lc__foot { display: flex; flex-direction: column; gap: 9px; padding: 8px 18px 4px; }
.lc__pager { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.lc__nav {
  width: 46px; height: 46px; border-radius: 50%;
  border: 1.5px solid var(--line-strong); background: var(--surface);
  display: grid; place-items: center; cursor: pointer; color: var(--ink-800);
  transition: all var(--dur-fast);
}
.lc__nav:hover:not(:disabled) { border-color: var(--jade-400); background: var(--jade-050); }
.lc__nav:disabled { opacity: 0.35; cursor: default; }
.lc__dots { display: flex; gap: 7px; flex-wrap: wrap; justify-content: center; flex: 1; }
.lc__dot { width: 7px; height: 7px; border-radius: 50%; background: var(--line); transition: all var(--dur-fast); }
.lc__dot--on { background: var(--jade-600); width: 18px; border-radius: 999px; }
.lc__actrow { display: flex; gap: 9px; }
.lc__speak {
  flex: 1; display: flex; align-items: center; justify-content: center; gap: 6px;
  border: 1.5px solid var(--line-strong); border-radius: 999px; padding: 9px 15px; min-height: 48px;
  background: var(--surface);
  color: var(--ink-800); font-size: 13px; font-weight: 800; cursor: pointer;
  transition: all var(--dur-fast);
}
.lc__speak:hover:not(:disabled) { border-color: var(--jade-400); background: var(--jade-050); }
.lc__speak--on { border-color: var(--jade-500); background: var(--jade-100); color: var(--jade-700); }
.lc__speak:disabled { opacity: 0.45; cursor: default; }
.lc__ttsnote { text-align: center; font-size: 11.5px; color: var(--text-3); }
.lc__export {
  flex: 1;
  display: flex; align-items: center; justify-content: center; gap: 6px;
  border: none; border-radius: 999px; padding: 9px 15px; min-height: 48px;
  background: var(--jade-600);
  color: var(--text-inverse); font-size: 13px; font-weight: 800; cursor: pointer;
}
.lc__export:disabled { opacity: 0.6; }
.lc__hint { text-align: center; font-size: 12.5px; color: var(--text-3); padding-bottom: calc(12px + env(safe-area-inset-bottom)); }
.lc__state { display: flex; flex-direction: column; align-items: center; gap: 10px; padding: 80px 20px; color: var(--text-3); }

/* 离屏导出模板 1080×1920 */
.lc__exportcard {
  position: fixed; left: -10000px; top: 0;
  width: 1080px; height: 1920px;
  background: #ffffff;
  padding: 110px 90px 90px;
  display: flex; flex-direction: column;
  font-family: var(--font-display);
}
.lc__expday { font-size: 44px; font-weight: 700; color: var(--jade-700); letter-spacing: 0.14em; margin-bottom: 44px; }
.lc__expname { font-size: 116px; font-weight: 800; line-height: 1.18; color: var(--ink-950); margin-bottom: 36px; }
.lc__expaddr { font-size: 48px; color: var(--text-2); line-height: 1.55; margin-bottom: 80px; }
.lc__exprow { display: flex; gap: 36px; margin-bottom: 70px; }
.lc__expcell {
  flex: 1; background: var(--paper); border: 3px solid var(--line-strong);
  border-radius: 28px; padding: 36px 44px;
  display: flex; flex-direction: column; gap: 10px;
}
.lc__expcell span { font-size: 36px; color: var(--text-3); font-weight: 600; }
.lc__expcell b { font-size: 88px; font-weight: 800; color: var(--ink-900); }
.lc__expfrom {
  font-size: 50px; font-weight: 700; color: var(--ink-950); line-height: 1.6;
  background: var(--paper); border-radius: 24px; padding: 30px 38px;
}
.lc__expbrand { margin-top: auto; display: flex; align-items: center; justify-content: space-between; gap: 24px; }
.lc__expbrand > span:last-child { font-size: 32px; color: var(--text-3); }
.lc__expseal {
  color: var(--gold); font-weight: 800; font-size: 44px;
  border: 5px solid var(--gold-bright);
  padding: 12px 22px; border-radius: 14px;
  transform: rotate(-4deg);
}
</style>