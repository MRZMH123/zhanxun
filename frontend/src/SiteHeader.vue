<script setup>
import { ref, nextTick, watch, onMounted, onUnmounted } from 'vue'
import BrandFeather from './BrandFeather.vue'

const props = defineProps({
  view: String, user: Object, busy: Boolean, unread: Boolean, paused: Boolean
})
const emit = defineEmits(['home','services','workspace','support','logout','motion'])
const menuOpen = ref(false)
const toggle = ref(null)
const mobileNav = ref(null)
const links = [
  { label:'首页', action:'home', href:'#top' },
  { label:'咨询服务', action:'services', href:'#services' },
  { label:'工作台', action:'workspace', href:'#/workspace' },
  { label:'订单客服', action:'support', href:'#/support' }
]
function navigate(action) {
  menuOpen.value = false
  emit(action)
}
function toggleMenu() {
  menuOpen.value = !menuOpen.value
  if (menuOpen.value) nextTick(() => mobileNav.value?.querySelector('a')?.focus())
}
function closeMenu() {
  menuOpen.value = false
  nextTick(() => toggle.value?.focus())
}
function dismiss(e) {
  if (menuOpen.value && !e.target.closest('.site-header')) menuOpen.value = false
}
function handleKeys(e) {
  if (menuOpen.value && e.key === 'Escape') closeMenu()
}
watch(() => props.view, () => { menuOpen.value = false })
onMounted(() => {
  document.addEventListener('pointerdown', dismiss)
  document.addEventListener('keydown', handleKeys)
})
onUnmounted(() => {
  document.removeEventListener('pointerdown', dismiss)
  document.removeEventListener('keydown', handleKeys)
})
</script>

<template>
  <header class="site-header nav" :class="{ 'menu-open': menuOpen }">
    <div class="wrap header-inner nav__inner">
      <a class="brand" href="#top" aria-label="栈讯首页" @click.prevent="navigate('home')">
        <BrandFeather :size="36" />
        <span class="brand-lockup"><span class="brand-name">栈讯</span><span class="brand-roman" aria-hidden="true">ZHANXUN</span></span>
      </a>
      <nav class="desktop-nav" aria-label="主导航">
        <a v-for="item in links" :key="item.action" :class="{ active: view===item.action }"
           :aria-current="view===item.action ? 'page' : undefined" :href="item.href" @click.prevent="navigate(item.action)">
          {{ item.label }}<i v-if="item.action==='support' && unread" class="unread-dot" aria-label="有未读回复"></i>
        </a>
      </nav>
      <div class="mast-actions">
        <button class="motion-control icon-button" type="button" :title="paused?'播放背景动画':'暂停背景动画'" :aria-label="paused?'播放背景动画':'暂停背景动画'" @click="emit('motion')">
          <svg v-if="paused" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true"><path d="m6 4 10 6-10 6z"/></svg>
          <svg v-else viewBox="0 0 20 20" fill="currentColor" aria-hidden="true"><path d="M5.5 4h3v12h-3zm6 0h3v12h-3z"/></svg>
        </button>
        <div v-if="user" class="header-user">
          <span class="account-name" :title="user.username">{{ user.username }}</span>
          <span class="role-name">{{ user.role==='boss'?'老板端':'客户端' }}</span>
          <button class="logout-link" type="button" :disabled="busy" @click="navigate('logout')">退出</button>
        </div>
        <a v-else-if="view!=='login'" class="nav-cta btn" href="#/login" @click.prevent="navigate('workspace')">登录工作台 <span aria-hidden="true">↗</span></a>
        <button ref="toggle" class="menu-toggle icon-button" aria-controls="mobile-navigation" :aria-expanded="menuOpen" :aria-label="menuOpen?'关闭导航':'打开导航'" @click="toggleMenu">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path :d="menuOpen?'M5 5l14 14M19 5 5 19':'M3 7h18M3 12h18M3 17h18'"/></svg>
        </button>
      </div>
    </div>
    <nav v-if="menuOpen" ref="mobileNav" id="mobile-navigation" class="mobile-navigation" aria-label="移动导航" @focusout="e => { if(e.relatedTarget && !$el.contains(e.relatedTarget)) menuOpen=false }">
      <a v-for="item in links" :key="item.action" :href="item.href" :aria-current="view===item.action ? 'page' : undefined" @click.prevent="navigate(item.action)">
        {{ item.label }}<i v-if="item.action==='support' && unread" class="unread-dot" aria-label="有未读回复"></i><span aria-hidden="true">↗</span>
      </a>
    </nav>
  </header>
</template>

<style scoped>
.site-header {
  background: #1b1320;
  background: color-mix(in srgb, var(--bg) 94%, transparent);
  backdrop-filter: blur(14px);
}
.brand-lockup { display: grid; align-content: center; gap: 3px; }
.brand-name { line-height: 1; }
.brand-roman { margin: 0; padding: 0; border: 0; font-size: 8px; letter-spacing: .14em; }
.nav-cta { border-radius: 99px; }
.icon-button { border-radius: 50%; }
@media (min-width: 701px) {
  .desktop-nav { align-items: center; gap: 0; }
  .desktop-nav a {
    border-radius: 99px;
    padding: 8px clamp(9px, 1.1vw, 18px);
    line-height: 1.4;
  }
  .desktop-nav a::after { display: none; }
  .desktop-nav a[aria-current="page"] { background: var(--surface-raised); color: var(--accent); }
  .desktop-nav a:hover { background: var(--surface); }
  .desktop-nav .unread-dot { top: 6px; right: 5px; }
}
@media (max-width: 700px) {
  .mobile-navigation a { position: relative; justify-content: flex-start; gap: 8px; }
  .mobile-navigation a[aria-current="page"] { color: var(--accent); }
  .mobile-navigation a span { margin-inline-start: auto; }
  .mobile-navigation .unread-dot { position: static; }
}
@media (max-width: 420px) {
  .brand .brand-feather { width: 30px; height: 30px; }
}
</style>

