<script setup>
import { useId } from 'vue'

defineProps({ size: { type: Number, required: true } })
const gradientId = useId()
</script>

<template>
  <svg class="brand-feather" :width="size" :height="size" viewBox="0 0 64 64" aria-hidden="true" focusable="false">
    <defs>
      <linearGradient :id="gradientId" gradientUnits="userSpaceOnUse" x1="12" y1="54" x2="52" y2="10">
        <stop class="feather-stop" stop-color="#ff70c9" />
        <stop class="feather-stop feather-middle" offset=".5" stop-color="#bb9aff" />
        <stop class="feather-stop feather-tip" offset="1" stop-color="#ffd3ef" />
      </linearGradient>
    </defs>
    <rect width="64" height="64" rx="16" fill="#211526" />
    <g fill="none" :stroke="'url(#' + gradientId + ')'" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round">
      <path d="M12 53C32 51 51 38 52 10 27 10 11 23 12 53Z" />
      <path d="M9 57 42 24M20 42l-1-10M28 34l-1-10M20 42l10-1M28 34l10-1" />
    </g>
  </svg>
</template>

<style scoped>
.brand-feather { display: block; flex: none; }
@media (prefers-reduced-motion: no-preference) {
  .feather-stop { animation: feather-spectrum 6s linear infinite; }
  .feather-middle { animation-delay: -2s; }
  .feather-tip { animation-delay: -4s; }
}
@keyframes feather-spectrum {
  0%, 100% { stop-color: #ff70c9; }
  33.333% { stop-color: #bb9aff; }
  66.667% { stop-color: #ffd3ef; }
}
</style>
