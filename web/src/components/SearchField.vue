<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

const props = withDefaults(defineProps<{
  modelValue: string
  placeholder?: string
  ariaLabel?: string
}>(), {
  placeholder: '',
  ariaLabel: ''
})

const emit = defineEmits<{
  'update:modelValue': [value: string]
  focus: []
  blur: []
}>()

const { t } = useI18n()
const input = ref<HTMLInputElement | null>(null)
const focused = ref(false)
const hasValue = computed(() => props.modelValue.trim().length > 0)

watch(hasValue, value => {
  if (!value && focused.value) input.value?.focus()
})

function onInput(event: Event) {
  emit('update:modelValue', (event.target as HTMLInputElement).value)
}

function clear() {
  emit('update:modelValue', '')
  input.value?.focus()
}
</script>

<template>
  <span class="search-field">
    <input
      ref="input"
      class="search-field__input"
      type="search"
      :value="modelValue"
      :placeholder="placeholder"
      :aria-label="ariaLabel || placeholder"
      enterkeyhint="search"
      autocomplete="off"
      @input="onInput"
      @focus="focused = true; emit('focus')"
      @blur="focused = false; emit('blur')"
    >
    <button
      v-if="hasValue"
      type="button"
      class="search-field__clear"
      :aria-label="t('destinations.clearSearch')"
      @click="clear"
    >
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
    </button>
  </span>
</template>

<style scoped>
.search-field { position: relative; display: flex; flex: 1; min-width: 0; align-items: center; }
.search-field__input { width: 100%; height: 44px; padding: 0 38px 0 14px; border: 1px solid var(--mini-line); border-radius: 12px; background: var(--mini-surface); color: var(--mini-text); font: inherit; font-size: 13.5px; outline: 0; appearance: none; }
.search-field__input::placeholder { color: var(--mini-text-2); opacity: 1; }
.search-field__input::-webkit-search-cancel-button { appearance: none; }
.search-field__input:focus { border-color: var(--mini-primary); box-shadow: 0 0 0 3px var(--mini-primary-soft); }
.search-field__clear { position: absolute; right: 6px; display: grid; place-items: center; width: 32px; height: 32px; padding: 0; border: 0; border-radius: 999px; background: transparent; color: var(--mini-text-2); cursor: pointer; }
.search-field__clear svg { width: 15px; height: 15px; }
.search-field__clear:hover { color: var(--mini-text); }
.search-field__clear:focus-visible { outline: 2px solid var(--mini-primary-deep); outline-offset: 1px; }
</style>
