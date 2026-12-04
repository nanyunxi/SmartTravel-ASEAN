<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ScenicCategoryIcon from '@/components/ScenicCategoryIcon.vue'
import SearchField from '@/components/SearchField.vue'
import { getCategorySlug } from '@/data/scenicCategory'
import {
  scenicCategories,
  scenicFilterLevels,
  type ScenicCategory,
  type ScenicLevel
} from '@/data/scenic'
import { hasActiveFilters, type ScenicFilterState, type ScenicSort, type VisitFilter } from '@/composables/scenicFilters'

const props = withDefaults(defineProps<{
  state: ScenicFilterState
  matchedCount: number
  /** 面板折叠态的 sessionStorage 隔离键（按页面/城市区分） */
  storageKey: string
  showSearch?: boolean
  showVisit?: boolean
  showSort?: boolean
  searchPlaceholder?: string
  /** 滚动收起（页面级滚动方向控制）；收起时搜索与按钮整体上移、高度顺势塌缩，inert 阻止焦点进入 */
  hideHead?: boolean
  /** 渐进收起偏移（px，0=完全显示）。传入时由页面滚动直接驱动（跟手，无 CSS 过渡），优先于 hideHead */
  headOffset?: number
}>(), {
  showSearch: false,
  showVisit: false,
  showSort: true,
  searchPlaceholder: '',
  hideHead: false,
  headOffset: undefined
})

const emit = defineEmits<{
  'update:state': [value: ScenicFilterState]
  clear: []
}>()

const { t } = useI18n()

const levelOptions = scenicFilterLevels as ScenicLevel[]
const categoryOptions = scenicCategories as ScenicCategory[]

const levelLabelKeys: Record<string, string> = {
  '5A': 'scenic.level.5A',
  '4A': 'scenic.level.4A',
  '3A': 'scenic.level.3A',
  '2A': 'scenic.level.2A',
  未评级: 'scenic.level.未评级'
}

const categoryLabelKeys: Record<string, string> = {
  自然山水: 'destinations.categoryNature',
  历史人文: 'destinations.categoryHistory',
  主题乐园: 'destinations.categoryTheme',
  红色: 'destinations.categoryRed',
  工业: 'destinations.categoryIndustry',
  乡村: 'destinations.categoryRural',
  其他: 'destinations.categoryOther'
}

/* ---- 折叠/展开状态：sessionStorage 按作用域记忆，首次进入默认收起 ---- */
const PANEL_PREFIX = 'zhiyou.v1.filterPanel.'
const open = ref(sessionStorage.getItem(PANEL_PREFIX + props.storageKey) === '1')

watch(() => props.storageKey, key => {
  open.value = sessionStorage.getItem(PANEL_PREFIX + key) === '1'
})

watch(open, value => {
  try { sessionStorage.setItem(PANEL_PREFIX + props.storageKey, value ? '1' : '0') } catch { /* 忽略 */ }
})

function toggleOpen() {
  open.value = !open.value
}

/* ---- 已选条件 ---- */
const activeCount = computed(() =>
  props.state.levels.length
  + props.state.categories.length
  + (props.state.visit !== 'all' ? 1 : 0)
  + (props.state.query.trim() ? 1 : 0)
)

const toggleAriaLabel = computed(() => activeCount.value
  ? `${t('destinations.filterToggle')}，${t('destinations.activeShort', { n: activeCount.value })}`
  : t('destinations.filterTitle'))

type ActiveChip = { key: string; label: string }
const activeChips = computed<ActiveChip[]>(() => {
  const chips: ActiveChip[] = []
  for (const level of props.state.levels) chips.push({ key: `level:${level}`, label: t(levelLabelKeys[level]) })
  for (const category of props.state.categories) chips.push({ key: `category:${category}`, label: t(categoryLabelKeys[category]) })
  if (props.state.visit === 'visited') chips.push({ key: 'visit:visited', label: t('destinations.filterVisited') })
  if (props.state.visit === 'unvisited') chips.push({ key: 'visit:unvisited', label: t('destinations.filterUnvisited') })
  const keyword = props.state.query.trim()
  if (keyword) chips.push({ key: 'query', label: `“${keyword}”` })
  return chips
})

function toggleLevel(level: ScenicLevel) {
  const levels = props.state.levels.includes(level)
    ? props.state.levels.filter(item => item !== level)
    : [...props.state.levels, level]
  emit('update:state', { ...props.state, levels })
}

function toggleCategory(category: ScenicCategory) {
  const categories = props.state.categories.includes(category)
    ? props.state.categories.filter(item => item !== category)
    : [...props.state.categories, category]
  emit('update:state', { ...props.state, categories })
}

function toggleVisit(value: Exclude<VisitFilter, 'all'>) {
  emit('update:state', { ...props.state, visit: props.state.visit === value ? 'all' : value })
}

function setSort(sort: ScenicSort) {
  emit('update:state', { ...props.state, sort })
}

function removeChip(key: string) {
  if (key.startsWith('level:')) return toggleLevel(key.slice(6) as ScenicLevel)
  if (key.startsWith('category:')) return toggleCategory(key.slice(9) as ScenicCategory)
  if (key === 'visit:visited' || key === 'visit:unvisited') return toggleVisit(key.slice(6) as Exclude<VisitFilter, 'all'>)
  if (key === 'query') return emit('update:state', { ...props.state, query: '' })
}

/* ---- head 行收起：布尔模式（hideHead，CSS 过渡补间）或渐进模式（headOffset，跟手驱动） ---- */
const HEAD_RANGE = 64
const headOffsetPx = computed(() => {
  if (props.headOffset != null) return Math.min(Math.max(props.headOffset, 0), HEAD_RANGE)
  return props.hideHead ? HEAD_RANGE : 0
})
const headHidden = computed(() => headOffsetPx.value >= 44)
const headStyle = computed(() => {
  const offset = headOffsetPx.value
  const shifted = Math.min(offset, 44)
  return {
    transform: `translateY(${-shifted}px)`,
    opacity: String(1 - shifted / 44),
    maxHeight: `${HEAD_RANGE - offset}px`
  }
})
</script>

<template>
  <section class="sfilter" :aria-label="t('destinations.filterTitle')">
    <!-- 常驻行：搜索框（可选）+ 实底筛选按钮，同一行右对齐；整体随滚动偏移收起/滑回 -->
    <div
      class="sfilter__head"
      :class="{ 'sfilter__head--instant': headOffset != null }"
      :style="headStyle"
      :inert="headHidden"
      :aria-hidden="headHidden"
    >
      <SearchField
        v-if="showSearch"
        class="sfilter__searchfield"
        :model-value="state.query"
        :placeholder="searchPlaceholder || t('destinations.searchPlaceholder')"
        @update:model-value="value => emit('update:state', { ...state, query: value })"
      />
      <button
        type="button"
        class="sfilter__toggle"
        :class="{ 'sfilter__toggle--open': open }"
        :aria-expanded="open"
        :aria-controls="`sfilter-panel-${storageKey}`"
        :aria-label="toggleAriaLabel"
        @click="toggleOpen"
      >
        <svg class="sfilter__funnel" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 5h16l-6 7v6l-4 2v-8L4 5Z" /></svg>
        <span class="sfilter__togglelabel">{{ t('destinations.filterToggle') }}</span>
        <span v-if="activeCount" class="sfilter__badge" aria-hidden="true">{{ activeCount }}</span>
        <svg class="sfilter__chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
      </button>
    </div>

    <!-- 折叠态：已选条件 chip 一行横向滚动，单个删除即时生效 -->
    <div v-if="!open && activeChips.length" class="sfilter__chipsrail" role="list" :aria-label="t('destinations.filterTitle')">
      <button
        v-for="chip in activeChips"
        :key="chip.key"
        type="button"
        role="listitem"
        class="sfilter__activechip"
        :aria-label="`${chip.label}, ${t('destinations.filterRemove')}`"
        @click="removeChip(chip.key)"
      >
        <span>{{ chip.label }}</span>
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
      </button>
    </div>

    <!-- 展开面板：grid-rows 高度过渡推挤下方内容，不遮挡 -->
    <div
      :id="`sfilter-panel-${storageKey}`"
      class="sfilter__panelwrap"
      :class="{ 'sfilter__panelwrap--open': open }"
    >
      <div class="sfilter__panel">
        <div class="sfilter__group" style="--i: 0" role="group" :aria-label="t('destinations.filterLevelLabel')">
          <span class="sfilter__grouplabel">{{ t('destinations.filterLevelShort') }}</span>
          <div class="sfilter__options">
            <button
              v-for="level in levelOptions"
              :key="level"
              type="button"
              class="sfilter__chip"
              :class="{ 'sfilter__chip--on': state.levels.includes(level) }"
              :data-level="level"
              :aria-pressed="state.levels.includes(level)"
              @click="toggleLevel(level)"
            >{{ t(levelLabelKeys[level]) }}</button>
          </div>
        </div>

        <div class="sfilter__group" style="--i: 1" role="group" :aria-label="t('destinations.filterTypeLabel')">
          <span class="sfilter__grouplabel">{{ t('destinations.filterTypeShort') }}</span>
          <div class="sfilter__options">
            <button
              v-for="category in categoryOptions"
              :key="category"
              type="button"
              class="sfilter__chip"
              :class="{ 'sfilter__chip--on': state.categories.includes(category) }"
              :data-category="category"
              :aria-pressed="state.categories.includes(category)"
              @click="toggleCategory(category)"
            >
              <ScenicCategoryIcon :slug="getCategorySlug(category)" :size="16" :state="state.categories.includes(category) ? 'active' : 'idle'" />
              <span>{{ t(categoryLabelKeys[category]) }}</span>
            </button>
          </div>
        </div>

        <div v-if="showVisit" class="sfilter__group" style="--i: 2" role="group" :aria-label="t('destinations.visitLabel')">
          <span class="sfilter__grouplabel">{{ t('destinations.visitLabel') }}</span>
          <div class="sfilter__options">
            <button
              type="button"
              class="sfilter__chip"
              :class="{ 'sfilter__chip--on': state.visit === 'visited' }"
              :aria-pressed="state.visit === 'visited'"
              @click="toggleVisit('visited')"
            >{{ t('destinations.filterVisited') }}</button>
            <button
              type="button"
              class="sfilter__chip"
              :class="{ 'sfilter__chip--on': state.visit === 'unvisited' }"
              :aria-pressed="state.visit === 'unvisited'"
              @click="toggleVisit('unvisited')"
            >{{ t('destinations.filterUnvisited') }}</button>
          </div>
        </div>

        <div v-if="showSort" class="sfilter__group" style="--i: 3" role="radiogroup" :aria-label="t('destinations.sortLabel')">
          <span class="sfilter__grouplabel">{{ t('destinations.sortLabel') }}</span>
          <div class="sfilter__options">
            <button
              v-for="option in ([{ value: 'level', labelKey: 'destinations.sortLevel' }, { value: 'name', labelKey: 'destinations.sortName' }] as const)"
              :key="option.value"
              type="button"
              class="sfilter__chip"
              :class="{ 'sfilter__chip--on': state.sort === option.value }"
              role="radio"
              :aria-checked="state.sort === option.value"
              @click="setSort(option.value)"
            >{{ t(option.labelKey) }}</button>
          </div>
        </div>

        <!-- 面板底部操作行：重置 + 实时结果数（点击收起） -->
        <div class="sfilter__actions">
          <button type="button" class="sfilter__reset" @click="emit('clear')">{{ t('destinations.filterReset') }}</button>
          <button type="button" class="sfilter__view" @click="open = false">
            {{ t('destinations.viewResults', { n: matchedCount }) }}
          </button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.sfilter { min-width: 0; background: var(--mini-bg); }

/* 常驻行：搜索框 + 筛选按钮同行（搜索 flex 撑满，按钮固定右侧）；高度由内容撑起，max-height 塌缩由内联样式驱动 */
.sfilter__head { display: flex; align-items: center; gap: 8px; transition: transform 200ms var(--mini-ease-out), opacity 200ms var(--mini-ease-out), max-height 200ms var(--mini-ease-out); }
/* 渐进模式：偏移由页面滚动逐像素驱动，关闭 CSS 过渡避免滞后 */
.sfilter__head--instant { transition: none; }
.sfilter__head[aria-hidden='true'] { pointer-events: none; overflow: hidden; }
.sfilter__searchfield { flex: 1; min-width: 0; }

/* 实底主色按钮：默认收起态；宽度由内容撑开（泰/越长文不写死） */
.sfilter__toggle { display: inline-flex; flex: none; align-items: center; gap: 6px; min-height: 44px; padding: 0 16px; border: 1px solid transparent; border-radius: 12px; background: var(--mini-primary); color: #ffffff; font-size: 13.5px; font-weight: 700; white-space: nowrap; cursor: pointer; transition: background 160ms var(--mini-ease-out), border-color 160ms var(--mini-ease-out), color 160ms var(--mini-ease-out); }
.sfilter__funnel { width: 16px; height: 16px; flex: none; }
/* 箭头随面板同步翻转 */
.sfilter__chevron { width: 15px; height: 15px; flex: none; transition: transform 160ms var(--mini-ease-out); }
.sfilter__toggle--open .sfilter__chevron { transform: rotate(180deg); transition-duration: 220ms; }
/* 按压反馈：背景变深，不用缩放 */
.sfilter__toggle:active { background: var(--mini-primary-deep); }

/* 展开态：浅色底 + 主色描边 + 主色文字，表示面板处于激活 */
.sfilter__toggle--open { background: var(--mini-primary-soft); border-color: var(--mini-primary); color: var(--mini-primary-deep); font-weight: 700; }
.sfilter__toggle--open:active { background: rgba(20, 103, 230, 0.14); }

/* 已选数量徽标：白底主色数字；展开态改主色底白字以保持可见 */
.sfilter__badge { display: grid; place-items: center; flex: none; min-width: 18px; height: 18px; padding: 0 4px; border-radius: 999px; background: #ffffff; color: var(--mini-primary); font-size: 11px; font-weight: 800; line-height: 18px; font-variant-numeric: tabular-nums; }
.sfilter__toggle--open .sfilter__badge { background: var(--mini-primary); color: #ffffff; }
.sfilter__toggle:focus-visible { outline: 2px solid var(--mini-primary-deep); outline-offset: 2px; }

/* 折叠态已选 chips：一行横向滚动 */
.sfilter__chipsrail { display: flex; gap: 6px; min-width: 0; padding: 6px 2px 2px; margin: 0 -2px; overflow-x: auto; overscroll-behavior-x: contain; scrollbar-width: none; }
.sfilter__chipsrail::-webkit-scrollbar { display: none; }
.sfilter__activechip { display: inline-flex; flex: none; align-items: center; gap: 5px; max-width: 180px; min-height: 36px; padding: 0 10px; border: 1px solid var(--mini-primary); border-radius: 999px; background: var(--mini-primary-soft); color: var(--mini-primary-deep); font-size: 12px; font-weight: 600; line-height: 16px; cursor: pointer; }
.sfilter__activechip > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sfilter__activechip svg { flex: none; width: 13px; height: 13px; }

/* 展开面板：高度过渡推挤下方内容 */
.sfilter__panelwrap { display: grid; grid-template-rows: 0fr; opacity: 0; transition: grid-template-rows 160ms var(--mini-ease-out), opacity 160ms var(--mini-ease-out); }
.sfilter__panelwrap--open { grid-template-rows: 1fr; opacity: 1; transition: grid-template-rows 220ms var(--mini-ease-out), opacity 220ms var(--mini-ease-out); }
.sfilter__panel { min-height: 0; overflow: hidden; }

/* 面板分组：依次淡入（30ms 错开，总时长 ≤260ms） */
.sfilter__group { display: flex; align-items: flex-start; gap: 10px; padding: 8px 0; border-bottom: 1px solid var(--mini-line-soft); }
.sfilter__panelwrap--open .sfilter__group { animation: sf-group-in 140ms var(--mini-ease-out) both; animation-delay: calc(var(--i, 0) * 30ms); }
@keyframes sf-group-in {
  from { opacity: 0; transform: translateY(-4px); }
  to { opacity: 1; transform: none; }
}
.sfilter__grouplabel { flex: none; width: 34px; padding-top: 12px; color: var(--text-3); font-size: 11px; font-weight: 700; white-space: nowrap; }
.sfilter__options { display: flex; flex: 1; min-width: 0; flex-wrap: wrap; gap: 6px; }
.sfilter__chip { position: relative; display: inline-flex; flex: none; align-items: center; justify-content: center; gap: 5px; min-height: 40px; padding: 0 13px; border: 1.5px solid var(--mini-line); border-radius: 999px; background: var(--mini-surface); color: var(--text-3); font-size: 12.5px; font-weight: 600; line-height: 18px; white-space: nowrap; cursor: pointer; transition: background 160ms, border-color 160ms, color 160ms; }
.sfilter__chip::after { content: ''; position: absolute; inset: -6px -2px; }
.sfilter__chip--on { border-color: var(--mini-primary); background: var(--mini-primary); color: #ffffff; font-weight: 700; }
.sfilter__chip--on svg { color: #ffffff; }
.sfilter__chip:focus-visible { outline-color: var(--mini-primary-deep); }

/* 面板底部操作行 */
.sfilter__actions { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 0 6px; }
.sfilter__reset { flex: none; min-height: 44px; padding: 0 4px; border: 0; background: transparent; color: var(--text-3); font-size: 13px; font-weight: 600; cursor: pointer; }
.sfilter__view { flex: 1; max-width: 220px; min-height: 44px; border: 0; border-radius: 12px; background: var(--mini-primary); color: #ffffff; font-size: 13.5px; font-weight: 700; cursor: pointer; transition: background 160ms; }

@media (hover: hover) and (pointer: fine) {
  .sfilter__chip:hover:not(.sfilter__chip--on) { border-color: var(--mini-primary); color: var(--mini-primary-deep); }
  .sfilter__reset:hover { color: var(--mini-primary-deep); }
  .sfilter__view:hover { background: var(--mini-primary-deep); }
  .sfilter__activechip:hover { border-color: var(--mini-primary-deep); }
}

/* 减弱动效：取消高度动画、箭头旋转与分组淡入，收起改为直接显隐 */
@media (prefers-reduced-motion: reduce) {
  .sfilter__panelwrap, .sfilter__chevron, .sfilter__head { transition: none !important; }
  .sfilter__panelwrap--open .sfilter__group { animation: none; }
  .sfilter__toggle--open .sfilter__chevron { transform: none; }
}
</style>
