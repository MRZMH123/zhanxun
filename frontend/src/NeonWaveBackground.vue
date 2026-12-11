<script setup>
// Each ribbon repeats after one SVG width. Translating the entire group keeps
// the individual strands on one timeline, including after pausing and resuming.
const period = 1440
const tau = 2 * Math.PI
function strand(index, count, { height, amplitude, spread, phase }) {
  const t = index / (count - 1) - 0.5
  const at = x => {
    const angle = tau * x / period + phase
    return height + t * spread + amplitude * Math.sin(angle + t * 1.9)
      + amplitude * 0.32 * Math.sin(2 * angle - t * 1.4)
  }
  const slope = x => (at(x + 0.5) - at(x - 0.5))
  const step = period / 12
  let path = 'M 0 ' + at(0).toFixed(2)
  for (let x = 0; x < period * 2; x += step) {
    const end = x + step
    path += ' C ' + (x + step / 3) + ' ' + (at(x) + slope(x) * step / 3).toFixed(2)
      + ' ' + (end - step / 3) + ' ' + (at(end) - slope(end) * step / 3).toFixed(2)
      + ' ' + end + ' ' + at(end).toFixed(2)
  }
  return path
}
function ribbon(count, shape) {
  return Array.from({length:count}, (_, i) => strand(i, count, shape))
}
const near = ribbon(27, { height: 641, amplitude: 122, spread: 65, phase: -0.87 })
const far = ribbon(15, { height: 310, amplitude: 111, spread: 40, phase: 2.4 })
</script>

<template>
  <div class="site-ground" aria-hidden="true">
    <svg class="tide" viewBox="0 0 1440 900" preserveAspectRatio="none" focusable="false">
      <defs>
        <linearGradient id="night-tide" x1="0" x2="1440" y1="0" y2="0" gradientUnits="userSpaceOnUse" spreadMethod="repeat">
          <stop stop-color="#ec71c7"/><stop offset=".24" stop-color="#ff9ad6"/>
          <stop offset=".54" stop-color="#b983ff"/><stop offset=".76" stop-color="#9564f0"/><stop offset="1" stop-color="#ec71c7"/>
        </linearGradient>
      </defs>
      <g class="tide-far" fill="none" stroke="url(#night-tide)">
        <path v-for="line in far" :key="line" :d="line" vector-effect="non-scaling-stroke"/>
      </g>
      <g class="tide-near" fill="none" stroke="url(#night-tide)">
        <path v-for="line in near" :key="line" :d="line" vector-effect="non-scaling-stroke"/>
      </g>
    </svg>
  </div>
</template>

<style scoped>
.site-ground {
  position: fixed; inset: 0; z-index: -1; overflow: hidden; pointer-events: none;
  background:
    radial-gradient(ellipse 59% 70% at 4% 48%, #752c635e, transparent 85%),
    radial-gradient(ellipse 70% 74% at 95% 19%, #9048c74a, transparent 80%),
    radial-gradient(ellipse 53% 50% at 63% 92%, #7f349048, transparent 83%),
    linear-gradient(125deg, #271426 0%, #301a3a 43%, #21152f 70%, #30182f 100%);
}
.tide { width: 100%; height: 100%; }
.tide-far { opacity: .22; stroke-width: .7; animation: tide-travel 50s linear infinite reverse; }
.tide-near { opacity: .55; stroke-width: .85; animation: tide-travel 32s linear infinite; }
.ground-quiet { background-color: #211423; }
.ground-quiet::after { content: ''; position: absolute; inset: 0; background-color: #140e1e55; }
.ground-quiet .tide { opacity: .58; }
@keyframes tide-travel { to { transform: translateX(-1440px); } }
@media (max-width: 700px) {
  .tide { width: 170%; margin-left: -40%; }
  .tide-near { opacity: .45; }
}
@media (prefers-reduced-motion: reduce) {
  .tide-far, .tide-near { animation: none; }
}
@media print { .site-ground { display: none; } }
</style>
