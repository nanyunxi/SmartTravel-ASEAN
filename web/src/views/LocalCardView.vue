<script setup lang="ts">
import { computed, ref, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '@/api/client'
import type { Itinerary, Stop } from '@/api/types'
import Icon from '@/components/Icon.vue'

const route = useRoute()
const router = useRouter()
const it = ref<Itinerary | null>(null)
const idx = ref(0)
const scroller = ref<HTMLElement | null>(null)

interface FlatStop extends Stop { dayIndex: number }
const flat = computed<FlatStop[]>(() => it.value?.plan_json.days.flatMap(d => d.stops.map(s => ({ ...s, dayIndex: d.day_index }))) ?? [])

onMounted(() => {
  try { it.value = api.getItinerary(Number(route.params.id)) } catch { it.value = null }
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
</script>

<template>
  <div class="lc" v-if="it && flat.length">
    <header class="lc__head">
      <div class="lc__title">
        <span class="seal">中</span>
        <div>
          <b>中文对照卡</b>
          <span>给司机 · 前台 · 警察看 / Hiển cho người địa phương</span>
        </div>
      </div>
      <button class="lc__exit" @click="router.push(`/itinerary/${it.id}`)">返回行程</button>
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
      <button class="lc__nav" :disabled="idx === 0" @click="go(idx - 1)"><Icon name="back" :size="18" /></button>
      <div class="lc__dots">
        <span v-for="(s, i) in flat" :key="i" class="lc__dot" :class="{ 'lc__dot--on': i === idx }" @click="go(i)" />
      </div>
      <button class="lc__nav" :disabled="idx === flat.length - 1" @click="go(idx + 1)"><Icon name="chevron" :size="18" /></button>
    </footer>
    <div class="lc__hint">左右滑动逐站 · {{ idx + 1 }} / {{ flat.length }}</div>
  </div>
</template>

<style scoped>
.lc { min-height: 100vh; min-height: 100dvh; background: #fffdf7; display: flex; flex-direction: column; }
.lc__head {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 14px 16px;
  background: var(--ink-900); color: var(--text-inverse);
}
.lc__title { display: flex; align-items: center; gap: 10px; }
.lc__title b { font-family: var(--font-display); font-size: 17px; font-weight: 900; display: block; }
.lc__title span { font-size: 10.5px; opacity: 0.75; }
.lc__exit {
  border: 1px solid rgba(255, 255, 255, 0.25); background: rgba(255, 255, 255, 0.08);
  color: var(--text-inverse); border-radius: 999px; padding: 6px 13px;
  font-size: 12px; font-weight: 700; cursor: pointer; flex: none;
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
  border-right: 1px dashed var(--line);
}
.lc__day { font-size: 14px; font-weight: 700; color: var(--cinnabar); letter-spacing: 0.12em; margin-bottom: 14px; }
.lc__name {
  font-family: var(--font-display);
  font-size: 44px; font-weight: 900; line-height: 1.2;
  color: #14201c; margin-bottom: 12px;
}
.lc__addr { font-size: 19px; color: #33413b; line-height: 1.6; margin-bottom: 26px; }
.lc__row { display: flex; gap: 14px; margin-bottom: 22px; }
.lc__cell {
  flex: 1; background: var(--paper); border: 1.5px solid var(--line);
  border-radius: 14px; padding: 12px 16px;
  display: flex; flex-direction: column; gap: 2px;
}
.lc__k { font-size: 13px; color: var(--text-3); font-weight: 600; }
.lc__v { font-size: 30px; font-weight: 900; color: var(--ink-900); }
.lc__v--small { font-size: 19px; }
.lc__from {
  font-size: 20px; font-weight: 700; color: #14201c; line-height: 1.65;
  border-left: 4px solid var(--cinnabar);
  padding-left: 14px;
}
.lc__sealmark {
  margin-top: auto; align-self: flex-end;
  font-family: var(--font-display);
  color: var(--cinnabar); font-weight: 900; font-size: 14px;
  border: 2px solid var(--cinnabar);
  padding: 4px 8px; border-radius: 6px;
  transform: rotate(-4deg);
  opacity: 0.85;
}
.lc__foot { display: flex; align-items: center; justify-content: space-between; padding: 10px 18px; gap: 12px; }
.lc__nav {
  width: 42px; height: 42px; border-radius: 50%;
  border: 1.5px solid var(--line); background: var(--surface);
  display: grid; place-items: center; cursor: pointer; color: var(--ink-800);
  transition: all var(--dur-fast);
}
.lc__nav:hover:not(:disabled) { border-color: var(--jade-400); background: var(--jade-050); }
.lc__nav:disabled { opacity: 0.35; cursor: default; }
.lc__dots { display: flex; gap: 6px; flex-wrap: wrap; justify-content: center; }
.lc__dot { width: 8px; height: 8px; border-radius: 50%; background: var(--line); cursor: pointer; transition: all var(--dur-fast); }
.lc__dot--on { background: var(--cinnabar); transform: scale(1.3); }
.lc__hint { text-align: center; font-size: 12px; color: var(--text-3); padding-bottom: calc(12px + env(safe-area-inset-bottom)); }
</style>