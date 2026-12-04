<script setup lang="ts">
import { useRouter } from 'vue-router'
import MeContributionList from '@/components/MeContributionList.vue'
import Icon from '@/components/Icon.vue'

const router = useRouter()
</script>

<template>
  <div class="me-feedback">
    <header class="topbar">
      <button type="button" class="topbar__back" :aria-label="$t('common.back')" @click="router.push('/me')"><Icon name="back" :size="16" /></button>
      <div class="topbar__title">{{ $t('me.contribution.title') }}</div>
    </header>
    <main class="me-feedback__body">
      <MeContributionList :limit="0" :show-view-all="false" />
    </main>
  </div>
</template>

<style scoped>
.me-feedback { min-height: 100vh; background: var(--paper); }
.me-feedback__body { max-width: var(--app-max); margin: 0 auto; padding: 16px 14px 32px; }
</style>
