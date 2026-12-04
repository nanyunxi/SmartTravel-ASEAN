<script setup lang="ts">
/* 东盟十国色细带（克制使用：仅首页顶部一条，国旗色取各国旗主色） */
const COLORS = [
  { c: '#f7e017', n: 'Brunei' },
  { c: '#032ea1', n: 'Cambodia' },
  { c: '#ce1126', n: 'Indonesia' },
  { c: '#002868', n: 'Laos' },
  { c: '#010066', n: 'Malaysia' },
  { c: '#34b233', n: 'Myanmar' },
  { c: '#0038a8', n: 'Philippines' },
  { c: '#ffffff', n: 'Singapore' },
  { c: '#2d2a4a', n: 'Thailand' },
  { c: '#da251d', n: 'Vietnam' }
]
</script>

<template>
  <div class="asean-band" role="presentation" :title="COLORS.map(x => x.n).join(' · ')">
    <span v-for="x in COLORS" :key="x.n" class="asean-band__seg" :style="{ background: x.c }" />
  </div>
</template>

<style scoped>
.asean-band { display: flex; height: 4px; width: 100%; }
.asean-band__seg { flex: 1; }
.asean-band__seg:nth-child(8) { box-shadow: inset 0 -1px 0 var(--line); }
</style>