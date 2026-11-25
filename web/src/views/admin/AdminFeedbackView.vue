<script setup lang="ts">
import { ref, computed } from 'vue'
import { api } from '@/api/client'
import { useUiStore } from '@/stores/ui'
import Icon from '@/components/Icon.vue'

const ui = useUiStore()
const version = ref(0)
const tab = ref<'pending' | 'done'>('pending')
const list = computed(() => {
  void version.value
  return tab.value === 'pending' ? api.listFeedback('pending') : api.listFeedback().filter(f => f.status !== 'pending')
})
function factOf(id: number | null) {
  return id ? api.getFact(id) : null
}
function review(id: number, accept: boolean) {
  api.reviewFeedback(id, accept)
  version.value++
  ui.toastKey(accept ? 'admin.acceptOk' : 'admin.rejectOk', 'success')
}
const KIND_LABEL: Record<string, string> = { wrong: '纠错', expired: '过期', missing: '缺失', onsite_answer: '现场求证' }
</script>

<template>
  <div class="afb">
    <div class="afb__tabs">
      <button :class="{ 'afb__tab--on': tab === 'pending' }" @click="tab = 'pending'">{{ $t('admin.feedbackQueue') }}</button>
      <button :class="{ 'afb__tab--on': tab === 'done' }" @click="tab = 'done'">{{ $t('admin.accepted') }} / {{ $t('admin.rejected') }}</button>
    </div>
    <div v-if="list.length" class="afb__list anim-stagger">
      <div v-for="f in list" :key="f.id" class="afb__item card">
        <div class="afb__head">
          <span class="tag" :class="f.kind === 'onsite_answer' ? 'tag--info' : 'tag--warn'">{{ KIND_LABEL[f.kind] }}</span>
          <b v-if="factOf(f.fact_id)">{{ factOf(f.fact_id)!.fact_key }}</b>
          <span class="afb__time num">{{ f.created_at.slice(0, 16).replace('T', ' ') }}</span>
        </div>
        <div class="afb__vals">
          <div class="afb__val">
            <span>{{ $t('admin.original') }}</span>
            <p>{{ factOf(f.fact_id)?.answer_text ?? '—' }}</p>
          </div>
          <div class="afb__val afb__val--user">
            <span>{{ $t('admin.userValue') }}</span>
            <p>{{ f.user_value }}</p>
          </div>
        </div>
        <p v-if="f.note" class="afb__note">{{ f.note }}</p>
        <div class="afb__acts">
          <template v-if="f.status === 'pending'">
            <button class="btn btn--primary btn--sm" @click="review(f.id, true)"><Icon name="check" :size="14" /> {{ $t('admin.accept') }}</button>
            <button class="btn btn--danger-ghost btn--sm" @click="review(f.id, false)"><Icon name="close" :size="14" /> {{ $t('admin.reject') }}</button>
          </template>
          <span v-else class="tag" :class="f.status === 'accepted' ? 'tag--ok' : 'tag--ghost'">{{ f.status === 'accepted' ? $t('admin.accepted') : $t('admin.rejected') }}</span>
        </div>
      </div>
    </div>
    <p v-else class="afb__none">{{ $t('common.empty') }}</p>
    <p class="demo-note">防污染规则：用户回填不能直接升 A 级；user 来源事实最高 reference，须管理员二次核实。</p>
  </div>
</template>

<style scoped>
.afb__tabs { display: flex; gap: 6px; margin-bottom: 14px; }
.afb__tabs button { border: 1.5px solid var(--line); background: var(--surface); border-radius: 999px; padding: 7px 15px; font-size: 12.5px; font-weight: 700; color: var(--text-2); cursor: pointer; }
.afb__tab--on { background: var(--ink-800); border-color: var(--ink-800); color: var(--text-inverse); }
.afb__list { display: flex; flex-direction: column; gap: 10px; }
.afb__item { padding: 13px 15px; }
.afb__head { display: flex; align-items: center; gap: 9px; flex-wrap: wrap; margin-bottom: 10px; }
.afb__head b { font-family: var(--font-mono); font-size: 12px; color: var(--ink-800); }
.afb__time { font-size: 10.5px; color: var(--text-3); margin-left: auto; }
.afb__vals { display: grid; grid-template-columns: 1fr 1fr; gap: 9px; }
.afb__val { background: var(--paper); border-radius: 10px; padding: 9px 11px; }
.afb__val span { font-size: 10.5px; font-weight: 800; color: var(--text-3); letter-spacing: 0.05em; }
.afb__val p { font-size: 12.5px; margin-top: 3px; line-height: 1.6; }
.afb__val--user { background: var(--blue-soft); }
.afb__val--user span { color: var(--river-blue-deep); }
.afb__note { font-size: 12px; color: var(--text-2); margin-top: 9px; }
.afb__acts { display: flex; gap: 8px; margin-top: 11px; }
.afb__none { color: var(--text-3); font-size: 12.5px; }
@media (max-width: 560px) { .afb__vals { grid-template-columns: 1fr; } }
</style>