<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import EditionChapters from './EditionChapters.vue'

const emit = defineEmits(['start', 'support'])

const props = defineProps({ motionPaused: Boolean })
const heroCopy = ref(null)
const titleAnimations = []
function finishTitleEntrance() {
  for (const animation of titleAnimations.splice(0)) animation.cancel()
}

onMounted(() => {
  if (props.motionPaused || matchMedia('(prefers-reduced-motion: reduce)').matches) return
  let delay = 60
  for (const line of heroCopy.value.querySelectorAll('.title-run')) {
    // Measure the real glyph edges: Latin letters and Chinese characters have different widths.
    const bounds = line.getBoundingClientRect()
    const node = line.firstChild
    if (!bounds.width || !node) continue
    const range = document.createRange()
    range.setStart(node, 0)
    const frames = [{ clipPath: 'inset(-.15em 100% -.15em 0)', easing: 'steps(1, end)' }]
    let offset = 0
    for (const character of node.textContent) {
      offset += character.length
      if (!character.trim()) continue
      range.setEnd(node, offset)
      const right = Math.max(0, (bounds.right - range.getBoundingClientRect().right) / bounds.width * 100)
      frames.push({ clipPath: `inset(-.15em ${right}% -.15em 0)`, easing: 'steps(1, end)' })
    }
    const duration = (frames.length - 1) * 80
    titleAnimations.push(line.animate(frames, { duration, delay, fill: 'backwards' }))
    delay += duration + 80
  }
})
watch(() => props.motionPaused, paused => { if (paused) finishTitleEntrance() })
onBeforeUnmount(finishTitleEntrance)

const chapters = [
  { id: 'workflow', number: '01', label: '咨询流程' },
  { id: 'knowledge', number: '02', label: '参考仓库' },
  { id: 'services', number: '03', label: '咨询方式' },
]
const indexBar = ref(null)
const currentChapter = ref('')
let scrollFrame = 0

function trackChapter() {
  if (scrollFrame) return
  scrollFrame = requestAnimationFrame(() => {
    scrollFrame = 0
    const index = indexBar.value.getBoundingClientRect()
    if (index.top > document.querySelector('.site-header').getBoundingClientRect().bottom + 2) {
      currentChapter.value = ''
      return
    }
    const headerEdge = index.bottom + 2
    let active = ''
    for (const { id } of chapters) {
      const section = document.getElementById(id)
      if (section && section.getBoundingClientRect().top <= headerEdge) active = id
    }
    currentChapter.value = active
  })
}
onMounted(() => {
  trackChapter()
  window.addEventListener('scroll', trackChapter, { passive: true })
  window.addEventListener('resize', trackChapter)
})
onBeforeUnmount(() => {
  window.removeEventListener('scroll', trackChapter)
  window.removeEventListener('resize', trackChapter)
  cancelAnimationFrame(scrollFrame)
})
</script>

<template>
  <section id="top" class="hero edition-cover" aria-labelledby="zx-title">
    <div class="wrap cover-inner">
      <div ref="heroCopy" class="cover-copy">
        <p class="cover-byline"><span class="byline-rule" aria-hidden="true"></span><span class="title-run">栈讯技术咨询工作室</span></p>
        <h1 id="zx-title"><span class="title-run">小团队的</span><br><span class="title-run cover-title-accent">AI 技术顾问</span></h1>
        <p class="cover-deck">从预算、工期和团队能力出发，为你的项目比较技术路线，写下可执行、可核对的方案。</p>
        <div class="cover-actions">
          <button type="button" class="cover-start" @click="emit('start')">开始咨询 <span aria-hidden="true">↗</span></button>
          <a class="cover-browse" href="#workflow">看咨询流程 <span aria-hidden="true">↓</span></a>
        </div>
      </div>
      <figure class="cover-art">
        <img src="/art/edition-feather.webp"
             srcset="/art/edition-feather-small.webp 768w, /art/edition-feather.webp 1536w"
             sizes="(max-width: 720px) min(100vw, 52svh, 540px), (max-width: 950px) and (max-aspect-ratio: 1/1) min(52svh, 540px), min(58vw, 810px)"
             alt="" width="1536" height="1024" fetchpriority="high" decoding="async">
      </figure>
    </div>
  </section>

  <nav ref="indexBar" class="chapter-index" aria-label="首页章节">
    <div class="wrap index-inner">
      <span class="index-label">本页目录</span>
      <a v-for="chapter in chapters" :key="chapter.id" :href="'#' + chapter.id"
         :aria-current="currentChapter === chapter.id ? 'location' : undefined">
        <span class="index-number" aria-hidden="true">{{ chapter.number }}</span>
        {{ chapter.label }}
        <span class="index-arrow" aria-hidden="true">↓</span>
      </a>
    </div>
  </nav>
  <EditionChapters @start="emit('start')" @support="emit('support')" />
</template>

<style scoped>
.edition-cover {
  position: relative;
  isolation: isolate;
  overflow: clip;
  display: grid;
  align-items: center;
  min-height: calc(100svh - var(--header-h) - var(--chapter-nav-h));
  background: linear-gradient(105deg, #211222b8, #21122260 68%, #21122280);
}
.cover-inner {
  position: relative;
  padding-block: clamp(60px, 8.4vh, 112px);
}
.cover-copy { position: relative; z-index: 1; width: max-content; max-width: 57%; }
.cover-byline {
  display: flex;
  gap: 13px;
  align-items: center;
  color: #edd9e4;
  font-size: clamp(13px, 1.1vw, 16px);
  font-weight: 600;
  letter-spacing: .09em;
  margin: 0 0 clamp(26px, 4vh, 45px);
}
.byline-rule { display: block; width: 32px; height: 2px; background: var(--accent); }
.edition-cover h1 {
  margin: 0;
  font-family: var(--editorial-serif);
  font-size: clamp(65px, 7.7vw, 119px);
  font-weight: 700;
  line-height: 1.07;
  letter-spacing: -.055em;
}
.title-run { display: inline-block; white-space: nowrap; }
.cover-title-accent {
  color: var(--accent);
  background: linear-gradient(115deg, #ffe1ec, #f2bbdb 62%, #cfacdd);
  -webkit-background-clip: text;
  background-clip: text;
  -webkit-text-fill-color: transparent;
}
.cover-deck {
  max-width: 25em;
  margin: clamp(24px, 3.4vh, 36px) 0 0;
  font-size: clamp(16px, 1.23vw, 19px);
  color: #e3cddd;
  line-height: 1.85;
}
.cover-actions { display: flex; flex-wrap: wrap; gap: 24px; align-items: center; margin-top: 30px; }
.cover-start,.cover-browse {
  display: inline-flex; min-height: 46px; align-items: center; gap: 12px;
  text-decoration: none; font-size: 15px; font-weight: 650;
}
.cover-start {
  padding-inline: 22px; border: 1px solid var(--accent); border-radius: 100px;
  color: var(--p-action-ink); background: var(--accent);
}
.cover-start:hover { background: #ffdbec; border-color: #ffdbec; }
.cover-browse { color: var(--ink); text-decoration: underline; text-underline-offset: 6px; text-decoration-color: #ac819b; }
.cover-browse:hover { color: var(--accent); }
.cover-art {
  pointer-events: none;
  position: absolute;
  width: min(58vw, 810px);
  top: 50%; right: clamp(-115px, -5vw, -26px);
  transform: translateY(-50%);
  margin: 0;
  mix-blend-mode: screen;
  mask-image: linear-gradient(90deg, transparent, black 18%, black 92%, transparent), linear-gradient(transparent, black 14%, black 86%, transparent);
  mask-composite: intersect;
}
.cover-art img { display: block; width: 100%; height: auto; }
@media (prefers-reduced-motion: no-preference) {
  .cover-art img { animation: feather-sheen 16s ease-in-out infinite; }
  @keyframes feather-sheen {
    0%,100% { filter: hue-rotate(0deg); }
    50% { filter: hue-rotate(-24deg); }
  }
}
.chapter-index {
  z-index: 15; position: sticky; top: var(--header-h);
  height: var(--chapter-nav-h); display: grid; align-items: stretch;
  border-block: 1px solid #63465a; background: #261725;
}
.index-inner { display: grid; grid-template-columns: minmax(100px, .75fr) repeat(3, minmax(0, 1fr)); }
.index-label, .index-inner a { display: flex; align-items: center; }
.index-label { color: #c7b1c2; font-size: 13px; }
.index-inner a {
  position: relative; gap: 12px; padding-inline: clamp(12px, 2vw, 30px);
  border-inline-start: 1px solid #50374a; color: #eadbe4; text-decoration: none;
  font-size: 15px; font-weight: 600;
}
.index-inner a:hover, .index-inner a[aria-current] { color: #ffe3ef; background: #392337; }
.index-inner a[aria-current]::after {
  content: ''; position: absolute; right: 0; left: 0; bottom: 0; height: 2px; background: var(--accent);
}
.index-number { color: var(--accent); font: 400 13px/1 Consolas, monospace; }
.index-arrow { margin-left: auto; color: var(--accent); font-size: 16px; }
@media (max-width: 720px), (max-width: 950px) and (max-aspect-ratio: 1/1) {
  .cover-inner { display: flex; flex-direction: column; align-items: start; padding-block: 28px; }
  .cover-copy { display: contents; }
  .cover-byline,.edition-cover h1,.cover-deck,.cover-actions { position: relative; z-index: 1; }
  .cover-byline { margin-bottom: 18px; gap: 9px; }
  .edition-cover h1 { font-size: clamp(49px, 10.8vw, 76px); }
  .cover-art {
    position: relative; top: auto; right: auto; transform: none; align-self: center;
    order: 1; width: min(100%, 52svh, 540px); margin: -1.5% 0;
  }
  .cover-deck { order: 2; max-width: 32em; margin: 0; line-height: 1.7; }
  .cover-actions { order: 3; margin-top: 18px; gap: 19px; }
  .cover-start,.cover-browse { min-height: 44px; }
}
@media (min-width: 721px) and (max-width: 950px) and (max-aspect-ratio: 1/1) {
  .cover-art { align-self: flex-end; margin-top: -50px; }
}
@media (max-width: 720px) {
  .index-inner { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .index-label,.index-arrow { display: none; }
  .index-inner a { justify-content: center; gap: 6px; padding-inline: 1px; font-size: 14px; }
  .index-inner a:first-of-type { border-left: 0; }
  .index-number { font-size: 11px; }
}
@media (forced-colors: active) { .cover-title-accent { -webkit-text-fill-color: CanvasText; } }
@media print, (prefers-reduced-motion: reduce) { .title-run { clip-path: none !important; } }
</style>
