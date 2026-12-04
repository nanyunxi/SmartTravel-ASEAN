<script lang="ts">
let seq = 0
</script>

<script setup lang="ts">
withDefaults(defineProps<{ band?: boolean }>(), { band: false })
const uid = `k${++seq}`
</script>

<template>
  <svg class="karst" :class="{ 'karst--band': band }" viewBox="0 0 800 320" preserveAspectRatio="xMidYMax slice" aria-hidden="true">
    <rect width="800" height="320" fill="#f8faf9" />
    <circle v-if="!band" cx="636" cy="72" r="21" fill="#ff7a59" opacity="0.9" />

    <!-- 远山 -->
    <g fill="#9bd3d8" opacity="0.5">
      <path d="M0 232 V178 Q14 128 30 172 Q40 148 54 176 Q66 138 84 178 Q96 158 108 182 V232 Z" />
      <path d="M120 232 V190 Q138 140 158 186 Q170 160 184 190 V232 Z" />
      <path d="M200 232 V172 Q222 110 246 168 Q258 140 274 172 Q288 150 302 178 V232 Z" />
      <path d="M320 232 V186 Q338 146 356 184 Q368 162 382 188 V232 Z" />
      <path d="M400 232 V170 Q424 104 450 166 Q464 136 480 170 Q494 148 510 176 V232 Z" />
      <path d="M530 232 V188 Q548 150 566 186 Q578 164 592 190 V232 Z" />
      <path d="M610 232 V174 Q632 118 656 170 Q668 146 684 174 Q698 154 712 180 V232 Z" />
      <path d="M730 232 V190 Q748 152 766 188 Q780 166 800 192 V232 Z" />
    </g>

    <!-- 中山 -->
    <g fill="#2fa4b0" opacity="0.72">
      <path d="M0 244 V196 Q30 120 62 190 Q78 156 96 194 V244 Z" />
      <path d="M110 244 V200 Q150 108 192 194 Q210 158 230 198 V244 Z" />
      <path d="M250 244 V192 Q286 116 324 188 Q342 152 362 192 V244 Z" />
      <path d="M380 244 V200 Q420 112 462 192 Q480 158 500 198 V244 Z" />
      <path d="M520 244 V194 Q556 122 594 190 Q612 156 632 194 V244 Z" />
      <path d="M650 244 V200 Q690 116 732 194 Q752 160 772 198 L800 206 V244 Z" />
    </g>

    <!-- 薄雾（静态） -->
    <ellipse cx="240" cy="230" rx="200" ry="12" fill="#ffffff" opacity="0.3" />
    <ellipse cx="580" cy="240" rx="230" ry="14" fill="#ffffff" opacity="0.26" />

    <!-- 近山 -->
    <g fill="#00e0ff">
      <path d="M0 256 V214 Q24 150 52 208 Q66 180 82 212 V256 Z" />
      <path d="M330 256 V228 Q352 192 376 226 Q390 206 404 230 V256 Z" />
      <path d="M688 256 V210 Q718 146 748 206 Q766 176 800 214 V256 Z" />
    </g>

    <!-- 江面 -->
    <rect y="252" width="800" height="68" fill="#00e0ff" />
    <g stroke="#cde7ea" stroke-width="1.6" fill="none" opacity="0.35" stroke-linecap="round">
      <path d="M30 272 q22 -6 44 0 t44 0 t44 0" />
      <path d="M420 284 q22 -6 44 0 t44 0 t44 0 t44 0" />
      <path d="M120 300 q22 -6 44 0 t44 0" />
      <path d="M600 264 q18 -5 36 0 t36 0" />
    </g>

    <!-- 渔舟（静态） -->
    <g transform="translate(150,266)">
      <path d="M0 8 Q30 15 62 8 L55 15 Q30 20 7 15 Z" fill="#0b2530" />
      <path d="M40 -8 l13 3 -13 3 z" fill="#0b2530" />
      <circle cx="45" cy="-1" r="3.2" fill="#0b2530" />
      <path d="M42 2 q5 2 5 7 l-8 0 q0 -5 3 -7z" fill="#0b2530" />
      <path d="M48 3 L66 -8" stroke="#0b2530" stroke-width="1.4" />
      <path d="M9 3 q3 -4 6 0 l-1 5 -4 0z" fill="#0b2530" />
      <path d="M10 8 q2 2 4 0" stroke="#0b2530" stroke-width="1.2" fill="none" />
    </g>
  </svg>
</template>

<style scoped>
.karst { width: 100%; height: 100%; display: block; }
</style>
