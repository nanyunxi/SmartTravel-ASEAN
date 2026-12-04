<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { guangxiCities, guangxiMapViewBox, type GuangxiCity } from '@/data/guangxiCities'
import Icon from './Icon.vue'

export type CityFootprintVisit = {
  count: number
  lastVisitAt?: string
}

const props = defineProps<{
  visits: Record<string, CityFootprintVisit>
  selected?: string
}>()
const emit = defineEmits<{ select: [slug: string] }>()
const { t } = useI18n()

const hovered = ref('')
const legendOpen = ref(true)
const animate = ref(false)
const revealed = ref(false)
let animationTimer: ReturnType<typeof setTimeout> | null = null

const viewBoxValues = computed(() => guangxiMapViewBox.split(' ').map(Number))
const litCities = computed(() => guangxiCities
  .filter(city => (props.visits[city.slug]?.count ?? 0) > 0)
  .sort((a, b) => (props.visits[b.slug]?.count ?? 0) - (props.visits[a.slug]?.count ?? 0)))
const litCount = computed(() => litCities.value.length)
const stageRef = ref<HTMLElement | null>(null)
const stageWidth = ref(0)
const stageHeight = ref(0)
const LABEL_LINE_HEIGHT = 16
const LABEL_MARGIN = 4
const LABEL_MAX_SHIFT = Math.min(18, LABEL_LINE_HEIGHT / 2)
let stageObserver: ResizeObserver | null = null
const activeSlug = computed(() => hovered.value || props.selected || '')
const activeCity = computed(() => guangxiCities.find(city => city.slug === activeSlug.value))
const selectedCity = computed(() => guangxiCities.find(city => city.slug === props.selected))
const selectedVisit = computed(() => selectedCity.value ? props.visits[selectedCity.value.slug] : undefined)
const cardVisitText = computed(() => {
  if (!selectedCity.value) return ''
  return selectedVisit.value?.count ? t('me.map.visits', { n: selectedVisit.value.count }) : t('me.map.notVisitedYet')
})
const cardRecentText = computed(() => selectedVisit.value?.lastVisitAt
  ? t('me.map.recent', { date: shortDate(selectedVisit.value.lastVisitAt) })
  : '')

type Point = { x: number; y: number }
type CityAnchor = Point & { inside: boolean; clamped: boolean }

function parsePathPolygons(d: string): Point[][] {
  const tokens = d.match(/[MLZ]|[-+]?(?:\d*\.)?\d+(?:e[-+]?\d+)?/gi) ?? []
  const polygons: Point[][] = []
  let current: Point[] = []
  let index = 0
  while (index < tokens.length) {
    const token = tokens[index].toUpperCase()
    if (token === 'M' || token === 'L') {
      const x = Number(tokens[index + 1])
      const y = Number(tokens[index + 2])
      if (token === 'M') {
        if (current.length > 1) polygons.push(current)
        current = [{ x, y }]
      } else {
        current.push({ x, y })
      }
      index += 3
    } else if (token === 'Z') {
      if (current.length > 1) polygons.push(current)
      current = []
      index += 1
    } else {
      index += 1
    }
  }
  if (current.length > 1) polygons.push(current)
  return polygons
}

function polygonMetrics(points: Point[]) {
  let crossSum = 0
  let xSum = 0
  let ySum = 0
  for (let index = 0; index < points.length; index += 1) {
    const current = points[index]
    const next = points[(index + 1) % points.length]
    const cross = current.x * next.y - next.x * current.y
    crossSum += cross
    xSum += (current.x + next.x) * cross
    ySum += (current.y + next.y) * cross
  }
  const signedArea = crossSum / 2
  if (Math.abs(signedArea) < 1e-12) return { x: 0, y: 0, area: 0 }
  return { x: xSum / (6 * signedArea), y: ySum / (6 * signedArea), area: Math.abs(signedArea) }
}

function areaCentroid(polygons: Point[][]) {
  const metrics = polygons.map(polygonMetrics).filter(item => item.area > 0)
  const area = metrics.reduce((sum, item) => sum + item.area, 0)
  if (!area) return { x: 0, y: 0 }
  return {
    x: metrics.reduce((sum, item) => sum + item.x * item.area, 0) / area,
    y: metrics.reduce((sum, item) => sum + item.y * item.area, 0) / area
  }
}

function closestPointOnSegment(point: Point, start: Point, end: Point): Point {
  const dx = end.x - start.x
  const dy = end.y - start.y
  const lengthSquared = dx * dx + dy * dy
  if (!lengthSquared) return start
  const t = Math.max(0, Math.min(1, ((point.x - start.x) * dx + (point.y - start.y) * dy) / lengthSquared))
  return { x: start.x + dx * t, y: start.y + dy * t }
}

function isInsidePath(path: SVGPathElement | null, point: Point) {
  if (!path || typeof DOMPoint === 'undefined') return false
  try {
    return path.isPointInFill(new DOMPoint(point.x, point.y))
  } catch {
    return false
  }
}

function nearestPointInPath(path: SVGPathElement | null, point: Point, polygons: Point[][]): Point {
  if (!path || isInsidePath(path, point)) return point
  let best: Point | null = null
  let bestDistance = Number.POSITIVE_INFINITY
  const steps = [0.0005, 0.001, 0.002, 0.004, 0.008, 0.016, 0.032, 0.064]
  for (const polygon of polygons) {
    const center = polygonMetrics(polygon)
    for (let index = 0; index < polygon.length; index += 1) {
      const edge = closestPointOnSegment(point, polygon[index], polygon[(index + 1) % polygon.length])
      const dx = center.x - edge.x
      const dy = center.y - edge.y
      const length = Math.hypot(dx, dy)
      if (!length) continue
      for (const step of steps) {
        const candidate = { x: edge.x + dx / length * step, y: edge.y + dy / length * step }
        const distance = Math.hypot(candidate.x - point.x, candidate.y - point.y)
        if (distance < bestDistance && isInsidePath(path, candidate)) {
          best = candidate
          bestDistance = distance
        }
      }
    }
  }
  if (best) return best
  const all = polygons.flat()
  const minX = Math.min(...all.map(item => item.x))
  const maxX = Math.max(...all.map(item => item.x))
  const minY = Math.min(...all.map(item => item.y))
  const maxY = Math.max(...all.map(item => item.y))
  for (let row = 0; row <= 32; row += 1) {
    for (let column = 0; column <= 32; column += 1) {
      const candidate = { x: minX + (maxX - minX) * column / 32, y: minY + (maxY - minY) * row / 32 }
      const distance = Math.hypot(candidate.x - point.x, candidate.y - point.y)
      if (distance < bestDistance && isInsidePath(path, candidate)) {
        best = candidate
        bestDistance = distance
      }
    }
  }
  return best ?? point
}

const cityPolygons = computed(() => Object.fromEntries(guangxiCities.map(city => [city.slug, parsePathPolygons(city.d)])) as Record<string, Point[][]>)

const boxes = computed(() => Object.fromEntries(guangxiCities.map(city => {
  const points = cityPolygons.value[city.slug].flat()
  return [city.slug, [Math.min(...points.map(item => item.x)), Math.min(...points.map(item => item.y)), Math.max(...points.map(item => item.x)), Math.max(...points.map(item => item.y))]]
})) as Record<string, [number, number, number, number]>)

const cityAnchors = computed<Record<string, CityAnchor>>(() => {
  if (!stageWidth.value) return {}
  return Object.fromEntries(guangxiCities.map(city => {
    const polygons = cityPolygons.value[city.slug]
    const centroid = areaCentroid(polygons)
    const path = stageRef.value?.querySelector<SVGPathElement>(`path[data-slug="${city.slug}"]`) ?? null
    const inside = isInsidePath(path, centroid)
    const anchor = inside ? centroid : nearestPointInPath(path, centroid, polygons)
    return [city.slug, { ...anchor, inside: isInsidePath(path, anchor), clamped: !inside }]
  }))
})

const infoText = computed(() => {
  const city = activeCity.value
  if (!city) return t('me.map.mapHint')
  const visit = props.visits[city.slug]
  if (!visit?.count) return `${cityName(city)} · ${t('me.map.never')}`
  const recent = visit.lastVisitAt ? ` · ${t('me.map.recent', { date: shortDate(visit.lastVisitAt) })}` : ''
  return `${cityName(city)} · ${t('me.map.visits', { n: visit.count })}${recent}`
})

function shortDate(value?: string) {
  return value ? value.slice(5) : ''
}

function animationOrder(slug: string) {
  return litCities.value.findIndex(city => city.slug === slug)
}

function badgeStyle(city: GuangxiCity) {
  const [viewX, viewY, viewWidth, viewHeight] = viewBoxValues.value
  const [minX, minY, maxX] = boxes.value[city.slug]
  return {
    left: `calc(${(maxX - viewX) / viewWidth * 100}% - 20px)`,
    top: `calc(${(minY - viewY) / viewHeight * 100}% + 6px)`
  }
}

type Box = { x: number; y: number; w: number; h: number }
type PlacedLabel = { slug: string; text: string; left: number; top: number; w: number; h: number; ax: number; ay: number; onLit: boolean; shift: number; dx: number; dy: number }
type LeaderLine = { slug: string; x1: number; y1: number; x2: number; y2: number }

function cityName(city: GuangxiCity) {
  const key = `me.map.cities.${city.slug}`
  const value = t(key)
  return value && value !== key ? value : city.nameZh
}

let measureCtx: CanvasRenderingContext2D | null = null
function textWidth(text: string) {
  if (!measureCtx) measureCtx = document.createElement('canvas').getContext('2d')
  if (!measureCtx) return text.length * 10.5
  const family = getComputedStyle(document.body).fontFamily || 'sans-serif'
  measureCtx.font = `600 10.5px ${family}`
  return measureCtx.measureText(text).width
}

function overlapArea(a: Box, b: Box) {
  const ox = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)
  const oy = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y)
  return ox > 0 && oy > 0 ? ox * oy : 0
}

/* 采样标签盒的左/中/右三点：全落在点亮色块上才用白字；半压蓝块的位置会被扣分 */
function litHits(box: Box, litPaths: SVGPathElement[]) {
  const W = stageWidth.value
  const H = stageHeight.value
  if (!W || !H || !litPaths.length || typeof DOMPoint === 'undefined') return 0
  const [viewX, viewY, viewWidth, viewHeight] = viewBoxValues.value
  const y = box.y + box.h / 2
  let hits = 0
  for (const ratio of [0.2, 0.5, 0.8]) {
    const point = new DOMPoint(viewX + (box.x + box.w * ratio) / W * viewWidth, viewY + y / H * viewHeight)
    for (const path of litPaths) {
      try {
        if (path.isPointInFill(point)) { hits++; break }
      } catch { /* 旧内核不支持时忽略 */ }
    }
  }
  return hits
}

/* 先算 14 个面积重心，再排标签；默认在重心，只有重叠时才在 8px 内让位。 */
const labels = computed<PlacedLabel[]>(() => {
  const W = stageWidth.value
  const H = stageHeight.value
  if (!W || !H || !Object.keys(cityAnchors.value).length) return []
  const [viewX, viewY, viewWidth, viewHeight] = viewBoxValues.value
  const toPxX = (unit: number) => (unit - viewX) / viewWidth * W
  const toPxY = (unit: number) => (unit - viewY) / viewHeight * H
  const offsets: Point[] = []
  for (let y = -LABEL_MAX_SHIFT; y <= LABEL_MAX_SHIFT; y += 1) {
    for (let x = -LABEL_MAX_SHIFT; x <= LABEL_MAX_SHIFT; x += 1) {
      if (Math.hypot(x, y) <= LABEL_MAX_SHIFT + 0.001) offsets.push({ x, y })
    }
  }
  offsets.sort((a, b) => Math.hypot(a.x, a.y) - Math.hypot(b.x, b.y))

  const occupied: Box[] = []
  const litPaths = guangxiCities
    .filter(city => (props.visits[city.slug]?.count ?? 0) > 0)
    .map(city => stageRef.value?.querySelector<SVGPathElement>(`path[data-slug="${city.slug}"]`))
    .filter((path): path is SVGPathElement => !!path)

  const defaultLabels = guangxiCities.map(city => {
    const text = cityName(city)
    const w = Math.ceil(textWidth(text)) + 3
    const h = LABEL_LINE_HEIGHT
    const anchor = cityAnchors.value[city.slug]
    const ax = toPxX(anchor.x)
    const ay = toPxY(anchor.y)
    return { city, text, w, h, ax, ay, box: { x: ax - w / 2, y: ay - h / 2, w, h } }
  })
  const riskBySlug = new Map(defaultLabels.map(label => [label.city.slug, defaultLabels.reduce((sum, other) => sum + (other.city.slug === label.city.slug ? 0 : overlapArea(label.box, other.box)), 0)]))
  const orderedCities = [...guangxiCities].sort((a, b) => (riskBySlug.get(b.slug) ?? 0) - (riskBySlug.get(a.slug) ?? 0) || a.area - b.area)

  const placed: PlacedLabel[] = []
  for (const city of orderedCities) {
    const text = cityName(city)
    const w = Math.ceil(textWidth(text)) + 3
    const h = LABEL_LINE_HEIGHT
    const anchor = cityAnchors.value[city.slug]
    const ax = toPxX(anchor.x)
    const ay = toPxY(anchor.y)
    const path = stageRef.value?.querySelector<SVGPathElement>(`path[data-slug="${city.slug}"]`) ?? null
    let best: Box = { x: ax - w / 2, y: ay - h / 2, w, h }
    let bestScore = Number.POSITIVE_INFINITY
    let bestHits = 0
    let bestShift = 0
    let bestDx = 0
    let bestDy = 0
    for (const offset of offsets) {
      const rawX = ax + offset.x - w / 2
      const rawY = ay + offset.y - h / 2
      const box: Box = {
        x: Math.min(Math.max(rawX, LABEL_MARGIN), Math.max(LABEL_MARGIN, W - w - LABEL_MARGIN)),
        y: Math.min(Math.max(rawY, LABEL_MARGIN), Math.max(LABEL_MARGIN, H - h - LABEL_MARGIN)),
        w, h
      }
      const centerX = box.x + w / 2
      const centerY = box.y + h / 2
      const shift = Math.hypot(centerX - ax, centerY - ay)
      const insideOwn = isInsidePath(path, {
        x: viewX + centerX / W * viewWidth,
        y: viewY + centerY / H * viewHeight
      })
      const collision = occupied.reduce((sum, other) => sum + overlapArea(box, other), 0)
      const hits = litHits(box, litPaths)
      const mixed = hits > 0 && hits < 3 ? 24 : 0
      const score = collision * 100000 + (insideOwn ? 0 : 10000) + mixed * 100 + shift
      if (score < bestScore) {
        bestScore = score
        best = box
        bestHits = hits
        bestShift = shift
        bestDx = centerX - ax
        bestDy = centerY - ay
        if (collision === 0 && insideOwn && mixed === 0) break
      }
    }
    occupied.push(best)
    placed.push({
      slug: city.slug,
      text,
      left: (best.x + w / 2) / W * 100,
      top: (best.y + h / 2) / H * 100,
      w, h, ax, ay,
      onLit: bestHits === 3,
      shift: bestShift,
      dx: bestDx,
      dy: bestDy
    })
  }
  return placed
})

/* 标签被挪开时补一条引线，指向原市中心 */
const leaders = computed<LeaderLine[]>(() => {
  const W = stageWidth.value
  const H = stageHeight.value
  if (!W || !H) return []
  const [viewX, viewY, viewWidth, viewHeight] = viewBoxValues.value
  const toUnitX = (px: number) => viewX + px / W * viewWidth
  const toUnitY = (px: number) => viewY + px / H * viewHeight
  const lines: LeaderLine[] = []
  for (const label of labels.value) {
    const lx = label.left / 100 * W
    const ly = label.top / 100 * H
    const dx = lx - label.ax
    const dy = ly - label.ay
    const dist = Math.hypot(dx, dy)
    if (dist < 0.5) continue
    const stop = Math.max(0.35, 1 - (Math.max(label.w, label.h) / 2 + 1) / dist)
    lines.push({
      slug: label.slug,
      x1: toUnitX(label.ax),
      y1: toUnitY(label.ay),
      x2: toUnitX(label.ax + dx * stop),
      y2: toUnitY(label.ay + dy * stop)
    })
  }
  return lines
})

function cityAriaLabel(city: GuangxiCity) {
  const count = props.visits[city.slug]?.count ?? 0
  return `${cityName(city)} · ${count ? t('me.map.visits', { n: count }) : t('me.map.never')}`
}

function select(slug: string) {
  emit('select', props.selected === slug ? '' : slug)
}

function clearSelection() {
  if (props.selected) emit('select', '')
}

function onKey(event: KeyboardEvent, slug: string) {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    select(slug)
  }
}

function clearHover(slug: string) {
  if (hovered.value === slug) hovered.value = ''
}

onMounted(() => {
  if (stageRef.value) {
    stageWidth.value = stageRef.value.clientWidth
    stageHeight.value = stageRef.value.clientHeight
    stageObserver = new ResizeObserver(entries => {
      const rect = entries[0]?.contentRect
      if (!rect) return
      stageWidth.value = rect.width
      stageHeight.value = rect.height
    })
    stageObserver.observe(stageRef.value)
    void document.fonts.ready.then(() => {
      stageWidth.value = stageRef.value?.clientWidth ?? stageWidth.value
      stageHeight.value = stageRef.value?.clientHeight ?? stageHeight.value
    })
  }
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    revealed.value = true
    return
  }
  animate.value = true
  requestAnimationFrame(() => requestAnimationFrame(() => { revealed.value = true }))
  animationTimer = setTimeout(() => { animate.value = false }, Math.max(0, litCities.value.length - 1) * 120 + 500)
})

onBeforeUnmount(() => {
  if (animationTimer) clearTimeout(animationTimer)
  stageObserver?.disconnect()
  stageObserver = null
})
</script>

<template>
  <div class="guangxi-map">
    <button type="button" class="guangxi-map__legend" :aria-expanded="legendOpen" @click="legendOpen = !legendOpen">
      <span class="guangxi-map__legendtitle">{{ t('me.map.legend') }}</span>
      <span v-if="legendOpen" class="guangxi-map__legenditems">
        <span><i class="guangxi-map__swatch"></i>{{ t('me.map.never') }}</span>
        <span><i class="guangxi-map__swatch guangxi-map__swatch--lit"></i>{{ t('me.map.once') }}</span>
        <span><i class="guangxi-map__swatch guangxi-map__swatch--many">2</i>{{ t('me.map.many') }}</span>
      </span>
      <Icon name="chevron" :size="12" :style="{ transform: legendOpen ? 'rotate(90deg)' : 'none' }" />
    </button>

    <div class="guangxi-map__info" aria-live="polite" :title="infoText">
      <slot name="info">{{ infoText }}</slot>
    </div>

    <div ref="stageRef" class="guangxi-map__stage" :style="{ aspectRatio: `${viewBoxValues[2]} / ${viewBoxValues[3]}` }" @click="clearSelection">
      <svg
        class="guangxi-map__svg"
        :viewBox="guangxiMapViewBox"
        role="img"
        :aria-label="t('me.map.aria', { n: litCount })"
      >
        <g class="guangxi-map__cities">
          <g
            v-for="city in guangxiCities"
            :key="city.slug"
            class="guangxi-map__city"
            :class="{ 'guangxi-map__city--lit': (visits[city.slug]?.count ?? 0) > 0 }"
          >
            <path
              class="guangxi-map__shape"
              :class="{ 'guangxi-map__shape--lit': (visits[city.slug]?.count ?? 0) > 0 && revealed, 'guangxi-map__shape--animate': animate && (visits[city.slug]?.count ?? 0) > 0 && revealed }"
              :style="{ '--city-order': animationOrder(city.slug) }"
              :d="city.d"
              :data-slug="city.slug"
              role="button"
              tabindex="0"
              :aria-label="cityAriaLabel(city)"
              @click.stop="select(city.slug)"
              @keydown="onKey($event, city.slug)"
              @mouseenter="hovered = city.slug"
              @mouseleave="clearHover(city.slug)"
              @focus="hovered = city.slug"
              @blur="clearHover(city.slug)"
            />
          </g>
        </g>
        <g v-if="leaders.length" class="guangxi-map__leaders" aria-hidden="true">
          <line v-for="line in leaders" :key="`lead-${line.slug}`" :data-slug="line.slug" :x1="line.x1" :y1="line.y1" :x2="line.x2" :y2="line.y2" />
        </g>
      </svg>
      <span
        v-for="label in labels"
        :key="`label-${label.slug}`"
        class="guangxi-map__maplabel"
        :class="{ 'guangxi-map__maplabel--lit': label.onLit }"
        :style="{ left: `${label.left}%`, top: `${label.top}%` }"
        :data-slug="label.slug"
        :data-shift="label.shift.toFixed(2)"
        :data-offset-x="label.dx.toFixed(2)"
        :data-offset-y="label.dy.toFixed(2)"
        :data-anchor-inside="cityAnchors[label.slug]?.inside"
        :data-anchor-clamped="cityAnchors[label.slug]?.clamped"
        aria-hidden="true"
      >{{ label.text }}</span>
      <span
        v-for="city in guangxiCities.filter(item => (visits[item.slug]?.count ?? 0) >= 2)"
        :key="`count-${city.slug}`"
        class="guangxi-map__count"
        :style="badgeStyle(city)"
        aria-hidden="true"
      >{{ visits[city.slug].count }}</span>
      <Transition name="guangxi-map__visitcard">
        <section v-if="selectedCity" class="guangxi-map__visitcard" role="status" aria-live="polite" aria-atomic="true" @click.stop>
          <button type="button" class="guangxi-map__visitcardclose" :aria-label="t('me.map.closeCard')" @click.stop="clearSelection">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18" /></svg>
          </button>
          <h3>{{ cityName(selectedCity) }}</h3>
          <p :key="`visit-${selectedCity.slug}`" class="guangxi-map__visittext">{{ cardVisitText }}</p>
          <p v-if="cardRecentText" :key="`recent-${selectedCity.slug}`" class="guangxi-map__visitcardrecent">{{ cardRecentText }}</p>
        </section>
      </Transition>
    </div>

    <details class="guangxi-map__accessible" open>
      <summary>{{ t('me.map.cityList') }}</summary>
      <div class="guangxi-map__list">
        <button
          v-for="city in guangxiCities"
          :key="`list-${city.slug}`"
          type="button"
          class="guangxi-map__row"
          :class="{ 'guangxi-map__row--on': selected === city.slug }"
          :aria-pressed="selected === city.slug"
          @click="select(city.slug)"
          @mouseenter="hovered = city.slug"
          @mouseleave="clearHover(city.slug)"
          @focus="hovered = city.slug"
          @blur="clearHover(city.slug)"
        >
          <span class="guangxi-map__rowname">{{ cityName(city) }}</span>
          <span class="guangxi-map__rowmeta">{{ (visits[city.slug]?.count ?? 0) > 0 ? t('me.map.visits', { n: visits[city.slug].count }) : t('me.map.never') }}<small v-if="visits[city.slug]?.lastVisitAt">{{ shortDate(visits[city.slug].lastVisitAt) }}</small></span>
        </button>
      </div>
    </details>

    <p class="guangxi-map__source">{{ t('me.map.source') }}</p>
  </div>
</template>

<style scoped>
.guangxi-map { min-width: 0; width: 100%; }
.guangxi-map__legend { display: flex; align-items: center; justify-content: flex-end; gap: 8px; width: 100%; min-height: 44px; padding: 0 2px; border: 0; background: transparent; color: var(--text-3); cursor: pointer; }
.guangxi-map__legendtitle { font-size: 11px; font-weight: 600; }
.guangxi-map__legenditems { display: grid; grid-template-columns: repeat(3, auto); gap: 10px; }
.guangxi-map__legenditems > span { display: inline-flex; align-items: center; gap: 4px; font-size: 11px; white-space: nowrap; }
.guangxi-map__legend svg { flex: none; transition: transform 150ms; }
.guangxi-map__swatch { display: inline-grid; place-items: center; flex: none; width: 11px; height: 11px; border-radius: 3px; background: #e8ebed; color: #ffffff; font-size: 7px; font-style: normal; font-weight: 700; line-height: 11px; }
.guangxi-map__swatch--lit { background: var(--mini-primary-deep); }
.guangxi-map__swatch--many { background: var(--mini-primary-deep); }
.guangxi-map__info { height: 24px; margin: 2px 0 6px; overflow: hidden; color: var(--text-3); font-size: 12px; line-height: 24px; white-space: nowrap; text-overflow: ellipsis; }
.guangxi-map__stage { position: relative; width: 100%; overflow: hidden; border-radius: var(--r-md); background: var(--paper); }
.guangxi-map__svg { display: block; width: 100%; height: 100%; }
.guangxi-map__cities { opacity: 1; }
.guangxi-map__city { cursor: pointer; outline: none; }
.guangxi-map__shape { fill: #e8ebed; stroke: #ffffff; stroke-width: 0.8; vector-effect: non-scaling-stroke; transition: fill 150ms, stroke 150ms; outline: none; }
.guangxi-map__shape:focus-visible { outline: none; }
.guangxi-map__shape:active { transform: none; }
.guangxi-map__city--lit .guangxi-map__shape--lit { fill: var(--mini-primary-deep); }
.guangxi-map__city:hover .guangxi-map__shape,
.guangxi-map__city:active .guangxi-map__shape { fill: #dce1e4; }
.guangxi-map__city--lit:hover .guangxi-map__shape,
.guangxi-map__city--lit:active .guangxi-map__shape { fill: var(--mini-primary-deep); }
.guangxi-map__shape--animate { animation: city-light 450ms var(--ease-out) both; animation-delay: calc(var(--city-order) * 120ms); }
.guangxi-map__leaders line { stroke: #8d9a96; stroke-width: 1; stroke-dasharray: 2 3; vector-effect: non-scaling-stroke; opacity: 0.45; }
.guangxi-map__maplabel { position: absolute; z-index: 1; display: block; color: #5c6c68; font-size: 10.5px; font-weight: 600; line-height: 16px; white-space: nowrap; transform: translate(-50%, -50%); pointer-events: none; }
.guangxi-map__maplabel--lit { color: #ffffff; }
.guangxi-map__count { position: absolute; z-index: 2; display: grid; place-items: center; width: 14px; height: 14px; border-radius: 50%; background: var(--mini-primary-deep); color: #ffffff; font-size: 9px; font-weight: 700; line-height: 14px; pointer-events: none; }
.guangxi-map__visitcard { position: absolute; z-index: 6; top: 10px; left: 50%; width: max-content; min-width: 176px; max-width: calc(100% - 24px); padding: 12px 48px 12px 14px; border: 1px solid var(--line); border-radius: 12px; background: var(--surface); color: var(--text); box-shadow: var(--shadow-1); transform: translateX(-50%); transform-origin: top center; }
.guangxi-map__visitcard h3 { overflow: hidden; color: var(--text); font-size: 14px; font-weight: 700; line-height: 20px; white-space: nowrap; text-overflow: ellipsis; }
.guangxi-map__visitcard p { margin-top: 2px; overflow: hidden; color: var(--text-3); font-size: 12px; line-height: 18px; white-space: nowrap; text-overflow: ellipsis; }
.guangxi-map__visitcard .guangxi-map__visitcardrecent { font-size: 11px; }
/* 到访次数单独弹出：每次切换城市时按新节点重新播放，不与整块卡片共用过渡 */
.guangxi-map__visittext { animation: visit-text-pop 260ms var(--ease-out) 70ms both; }
.guangxi-map__visitcardrecent { animation: visit-text-pop 260ms var(--ease-out) 130ms both; }
.guangxi-map__visitcardclose { position: absolute; top: 0; right: 0; display: grid; place-items: center; width: 44px; height: 44px; padding: 0; border: 0; background: transparent; color: var(--text-3); cursor: pointer; }
.guangxi-map__visitcardclose svg { width: 18px; height: 18px; }
.guangxi-map__visitcard-enter-active { transition: opacity 200ms var(--ease-out), transform 200ms var(--ease-out); }
.guangxi-map__visitcard-leave-active { transition: opacity 140ms var(--ease-out), transform 140ms var(--ease-out); }
.guangxi-map__visitcard-enter-from { opacity: 0; transform: translate(-50%, -10px) scale(.96); }
.guangxi-map__visitcard-enter-to { opacity: 1; transform: translate(-50%, 0) scale(1); }
.guangxi-map__visitcard-leave-from { opacity: 1; transform: translate(-50%, 0) scale(1); }
.guangxi-map__visitcard-leave-to { opacity: 0; transform: translate(-50%, -6px) scale(.98); }
.guangxi-map__accessible { margin-top: 10px; overflow: hidden; border: 1px solid var(--line-soft); border-radius: 12px; background: var(--surface); }
.guangxi-map__accessible summary { min-height: 44px; padding: 0 12px; color: var(--text); font-size: 12px; font-weight: 700; line-height: 44px; cursor: pointer; }
.guangxi-map__list { border-top: 1px solid var(--line-soft); }
.guangxi-map__row { display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%; min-height: 44px; padding: 0 12px; border: 0; border-bottom: 1px solid var(--line-soft); background: var(--surface); color: var(--text); text-align: left; cursor: pointer; }
.guangxi-map__row:last-child { border-bottom: 0; }
.guangxi-map__row--on { background: var(--mini-primary-soft); }
.guangxi-map__rowname { font-size: 13px; font-weight: 600; }
.guangxi-map__rowmeta { display: inline-flex; align-items: center; gap: 8px; color: var(--text-3); font-size: 11px; white-space: nowrap; }
.guangxi-map__rowmeta small { font-size: 10px; font-variant-numeric: tabular-nums; }
.guangxi-map__source { margin-top: 8px; color: var(--text-3); font-size: 10.5px; line-height: 1.5; }
.guangxi-map__city:focus-visible { outline: none; }
.guangxi-map__shape:focus-visible { stroke: var(--mini-primary-deep); stroke-width: 1.5; }
.guangxi-map__row:focus-visible { outline-color: var(--mini-primary-deep); }
@keyframes city-light {
  from { fill: #e8ebed; }
  to { fill: var(--mini-primary-deep); }
}
@keyframes visit-text-pop {
  from { opacity: 0; transform: translateY(5px) scale(.82); }
  to { opacity: 1; transform: none; }
}
@media (prefers-reduced-motion: reduce) {
  .guangxi-map__shape--animate { animation: none; }
  .guangxi-map__shape, .guangxi-map__count { transition: none; }
  .guangxi-map__visittext, .guangxi-map__visitcardrecent { animation: none; }
  .guangxi-map__visitcard-enter-active,
  .guangxi-map__visitcard-leave-active { transition: none; }
  .guangxi-map__visitcard-enter-from,
  .guangxi-map__visitcard-enter-to,
  .guangxi-map__visitcard-leave-from,
  .guangxi-map__visitcard-leave-to { opacity: 1; transform: translateX(-50%); }
}
@media (hover: hover) and (pointer: fine) {
  .guangxi-map__row:hover { background: var(--mini-primary-soft); }
}
</style>
