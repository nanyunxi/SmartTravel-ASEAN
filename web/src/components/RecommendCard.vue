/**
 * 结构化推荐卡（首页五入口：景点 / 文化 / 住宿 / 美食）。
 *
 * 硬约束（提示词 §5.2）：门票与营业时间只来自 `fact_records`。
 * 后端 / mock 取不到时为 `null`，这里显示「暂无公开数据」——**不用占位文案冒充事实**。
 * 图片：只有 `web/src/data/scenicImages.ts` 命中的景区才显示（覆盖率约 13.5%），
 * 未命中就不显示整块，避免「有图 / 无图」被误读成「有据 / 无据」。
 */
<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ChatMessage, RecommendItem } from '@/api/types'
import Icon from './Icon.vue'

const props = defineProps<{ recommend: NonNullable<ChatMessage['recommend']>; active: boolean }>()

const { t, te } = useI18n()

const titleKey = computed(() => {
  const key = `recommend.${props.recommend.scope}.title`
  return te(key) ? key : 'recommend.sights.title'
})

/* 本地名称按当前界面语种取，缺失回退中文原名（内容层恒有中文） */
function nameOf(it: RecommendItem) {
  return it.name || it.name_en || ''
}

/* 门票 / 营业时间：null 表示无公开依据，必须如实说明（验收 #2 / #3） */
function factOrNoData(value: string | null | undefined) {
  return value && value.trim() ? value : t('recommend.noData')
}

function hasFacts(it: RecommendItem) {
  return Boolean(it.open_hours || it.ticket)
}

/* 来源：一条推荐卡里可能引用多条事实，去重后只显示前两条，避免卡片过高 */
const sourceTitles = (it: RecommendItem) =>
  [...new Set(it.citations.map(c => c.source_title).filter(Boolean))].slice(0, 2)
</script>

<template>
  <section class="rec card" :class="{ 'rec--done': !active }">
    <header class="rec__head">
      <Icon name="spark" :size="15" />
      <b>{{ $t(titleKey) }}</b>
      <span v-if="recommend.city" class="rec__city">{{ recommend.city }}</span>
    </header>

    <!-- 没有任何可推荐内容：如实给出原因，不留空白卡 -->
    <p v-if="!recommend.items.length" class="rec__empty">
      {{ recommend.unavailable_reason ? $t('recommend.unavailable') : $t('recommend.unavailable') }}
    </p>

    <!-- 默认只显示「名称 + 等级/评分 + 地址」一行一屏内看完；
         营业时间 / 门票 / 出处折叠进 <details>，用户想看细节再展开。
         为什么改：用户反馈"不要一个超级长的景点词条让用户选择"——
         6 条 × 每条 4 行事实 = 一屏长文，淹没了真正要问的问题（去哪个城市）。 -->
    <ul v-else class="rec__list">
      <li v-for="it in recommend.items" :key="it.poi_id" class="rec__item">
        <div class="rec__name">
          <b>{{ nameOf(it) }}</b>
          <span v-if="it.level" class="tag tag--jade">{{ it.level }}</span>
          <span v-if="it.theme" class="tag tag--gold">{{ it.theme }}</span>
          <!-- 餐饮没有 A 级等级，用公开评分代替（值来自高德 biz_ext.rating） -->
          <span v-if="it.rating != null" class="tag tag--warn rec__rating">{{ it.rating.toFixed(1) }}</span>
        </div>
        <p v-if="it.address" class="rec__addr">{{ it.address }}</p>

        <!-- 折叠区：事实与出处。无任何事实时仍如实说明「暂无公开数据」 -->
        <details class="rec__more">
          <summary>{{ $t('recommend.moreDetail') }}</summary>
          <dl class="rec__facts">
            <div class="rec__fact">
              <dt>{{ $t('recommend.openHours') }}</dt>
              <dd :class="{ 'rec__nodata': !it.open_hours }">{{ factOrNoData(it.open_hours) }}</dd>
            </div>
            <div class="rec__fact">
              <dt>{{ $t('recommend.ticket') }}</dt>
              <dd :class="{ 'rec__nodata': !it.ticket }">{{ factOrNoData(it.ticket) }}</dd>
            </div>
          </dl>
          <!-- 出处：与行程页同一套「每条事实带出处」的口径 -->
          <p v-if="sourceTitles(it).length" class="rec__src">
            <Icon name="doc" :size="12" />
            <span v-for="s in sourceTitles(it)" :key="s">{{ s }}</span>
          </p>
          <p v-else-if="!hasFacts(it)" class="rec__src rec__src--none">{{ $t('recommend.noData') }}</p>
        </details>
      </li>
    </ul>

    <p class="rec__hint">{{ $t('recommend.hint') }}</p>
  </section>
</template>

<style scoped>
.rec { padding: 12px 14px; background: var(--jade-050); box-shadow: none; border: 1px solid var(--jade-200); }
.rec--done { opacity: 0.96; }
.rec__head { display: flex; align-items: center; gap: 7px; font-size: 14px; color: var(--jade-700); margin-bottom: 10px; }
.rec__city { margin-left: auto; font-size: 12px; color: var(--text-3); font-weight: 600; }
.rec__empty { font-size: 13px; color: var(--text-3); line-height: 1.6; }
.rec__list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.rec__item { padding: 10px 11px; background: var(--surface); border-radius: var(--r-sm); }
.rec__name { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.rec__name b { font-size: 13.5px; color: var(--ink-900); }
.rec__addr { margin-top: 4px; font-size: 11.5px; color: var(--text-3); line-height: 1.5; }
/* 折叠区：默认收起，避免 6 条 × 4 行事实堆成一屏长文 */
.rec__more { margin-top: 7px; }
.rec__more > summary {
  font-size: 11.5px; color: var(--jade-700); font-weight: 700;
  cursor: pointer; list-style: none; padding: 3px 0;
}
.rec__more > summary::-webkit-details-marker { display: none; }
.rec__more > summary::before { content: '▸ '; font-size: 10px; }
.rec__more[open] > summary::before { content: '▾ '; }
.rec__facts { display: flex; flex-direction: column; gap: 3px; margin: 7px 0 0; }
.rec__fact { display: flex; gap: 8px; font-size: 12px; line-height: 1.5; }
.rec__fact dt { flex: none; width: 4.2em; color: var(--text-3); font-weight: 700; }
.rec__fact dd { margin: 0; color: var(--text); }
/* 无公开数据：用次要色 + 斜体，与「有事实」的行在视觉上区分开 */
.rec__nodata { color: var(--text-3); font-style: italic; }
.rec__src { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; margin-top: 7px; font-size: 11px; color: var(--text-3); }
.rec__src--none { font-style: italic; }
.rec__hint { margin-top: 10px; font-size: 11px; color: var(--text-3); line-height: 1.6; }
</style>
