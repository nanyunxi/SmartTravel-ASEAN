<script setup lang="ts">
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { serviceGroups } from '@/data/services'
import Icon from '@/components/Icon.vue'

/* /services 紧急与服务信息：信息层只读，无 tabbar（不入标签返回栈），顶栏返回 */
const router = useRouter()
const { t } = useI18n()

function goBack() {
  if (window.history.state && window.history.state.back != null) router.back()
  else router.push('/')
}
</script>

<template>
  <div class="svc">
    <header class="topbar svc__top">
      <button type="button" class="topbar__back" :aria-label="$t('common.back')" @click="goBack"><Icon name="back" :size="16" /></button>
      <div class="topbar__title">{{ $t('services.title') }}</div>
    </header>

    <main class="svc__body">
      <p class="svc__sub">{{ $t('services.subtitle') }}</p>

      <section v-for="g in serviceGroups" :key="g.id" class="svc__group card" :aria-labelledby="`svc-${g.id}-title`">
        <h2 :id="`svc-${g.id}-title`" class="svc__grouptitle">
          <Icon :name="g.icon" :size="16" /> {{ $t(g.titleKey) }}
        </h2>
        <p v-if="g.noteKey" class="svc__note">{{ $t(g.noteKey) }}</p>
        <div class="svc__entries">
          <component
            :is="e.tel ? 'a' : 'div'"
            v-for="e in g.entries"
            :key="e.id"
            class="svc__entry"
            :href="e.tel ? `tel:${e.tel}` : undefined"
          >
            <span>{{ $t(e.labelKey) }}</span>
            <b v-if="e.tel" class="num svc__tel">{{ e.tel }}</b>
          </component>
        </div>
        <small class="svc__src">{{ g.source.name }} · {{ g.source.capturedAt }}</small>
      </section>

      <p class="svc__foot">{{ $t('services.footer') }}</p>
    </main>
  </div>
</template>

<style scoped>
.svc { min-height: 100vh; background: var(--paper); }
.svc__top { position: sticky; top: 0; z-index: 50; }
.svc__body { max-width: var(--app-max); margin: 0 auto; padding: 14px 14px calc(24px + env(safe-area-inset-bottom)); }
.svc__sub { margin-bottom: 12px; color: var(--text-3); font-size: 12.5px; line-height: 1.6; }
.svc__group { padding: 14px 16px; margin-bottom: 12px; }
.svc__grouptitle { display: flex; align-items: center; gap: 7px; font-family: var(--font-display); font-size: 15px; font-weight: 800; color: var(--ink-900); }
.svc__note { margin-top: 7px; color: var(--text-2); font-size: 12px; line-height: 1.65; }
.svc__entries { display: flex; flex-direction: column; margin-top: 6px; }
.svc__entry { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 48px; padding: 8px 0; border-bottom: 1px solid var(--line-soft); color: var(--text); font-size: 13px; text-decoration: none; }
.svc__entry:last-child { border-bottom: 0; }
a.svc__entry:active { background: var(--jade-050); }
.svc__tel { flex: none; color: var(--jade-700); font-size: 15px; font-weight: 800; }
.svc__src { display: block; margin-top: 8px; color: var(--text-3); font-size: 10.5px; line-height: 1.5; overflow-wrap: anywhere; }
.svc__foot { color: var(--text-3); font-size: 11.5px; text-align: center; line-height: 1.6; }
</style>
