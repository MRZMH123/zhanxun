<script setup>
import { ref, reactive, computed, nextTick, onMounted, onUnmounted } from 'vue'
import { hasSavedSession, saveSession, requestId, sessionFetch, downloadUrl } from './session.js'
import BossWorkspace from './BossWorkspace.vue'
import SiteHeader from './SiteHeader.vue'
import BrandFeather from './BrandFeather.vue'
import HomeLanding from './HomeLanding.vue'
import PaymentCheckout from './PaymentCheckout.vue'
import NeonWaveBackground from './NeonWaveBackground.vue'

const user = ref(null), orders = ref([]), detail = ref(null), reports = ref([]), events = ref([])
const monitor = ref(null), human = ref([]), error = ref(''), message = ref(''), busy = ref(false)
const quota = ref(null)
const cancelTarget = ref(null), cancelNoButton = ref(null)
const supportOrder = ref(null), supportMessages = ref([]), supportDraft = ref(''), unreadSupport = ref([])
const supportPicker = ref(false), bossSupportRequest = ref(0)
const visibleOrders = computed(() => orders.value.filter(order => order.status !== 'cancelled'))
const countdownSeconds = ref(null)
const initialHash = location.hash
const view = ref(['#/login','#/workspace','#/payment'].includes(initialHash) ? initialHash.slice(2) : 'home')
const mainContent = ref(null)
const sessionLoading = ref(true)
const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
let savedMotion = null
try { savedMotion = localStorage.getItem('zhanxun.pauseMotion') } catch { /* optional preference */ }
const motionPaused = ref(savedMotion === null ? reduceMotion.matches : savedMotion === 'true')
function syncMotion() {
  document.documentElement.toggleAttribute('data-paused', motionPaused.value)
}
function toggleMotion() {
  motionPaused.value = !motionPaused.value
  savedMotion = String(motionPaused.value)
  try { localStorage.setItem('zhanxun.pauseMotion', savedMotion) } catch { /* session preference still applies */ }
  syncMotion()
}
function followMotionPreference() {
  if (savedMotion === null) { motionPaused.value = reduceMotion.matches; syncMotion() }
}
syncMotion()
async function showServices() {
  if (view.value !== 'home') goHome()
  await nextTick()
  if (location.hash !== '#services') history.pushState(null, '', '#services')
  document.getElementById('services')?.scrollIntoView({behavior: motionPaused.value ? 'instant' : 'smooth'})
}
const checkout = ref(null)
const checkoutStorage = 'zhanxun.checkout'
const auth = reactive({ username: '', password: '' })
const form = reactive({ customer: '演示客户', goal: '做一个可运行的需求咨询系统', budget: 5000, ability: '基础编程', timeline: '两周', scenario: 'demo', consultation_mode: 'free' })
const supplement = ref('需要登录、订单管理、报告审批和下载；预算为硬约束。'), comment = ref('')
const constraintsText = ref('')
const constraintEdit = ref(null)
const editingConstraints = computed(() => constraintEdit.value?.id === detail.value?.id &&
  constraintEdit.value?.revision === detail.value?.revision && !!detail.value)
const feedback = reactive({ rating: 5, scope: 'private', comment: '' })
const labels = { queued: '排队中', processing: '处理中', awaiting_input: '待补充需求', pending_approval: '待老板审批', approved: '已批准', delivered: '已完成', cancelled: '已撤销', needs_human: '需要人工处理', pending: '待执行', leased: '已领取', running: '运行中', succeeded: '成功', failed: '失败/已失效' }
const stages = { requirement: '需求', research: '研究', architecture: '架构', review: '审核' }
const requestKeys = new Map()
let timer, countdownTimer, countdownAnchor = null, selectionVersion = 0

const countdownText = computed(() => {
  if (countdownSeconds.value == null) return '北京时间暂无法校准'
  const seconds = Math.max(0, countdownSeconds.value)
  return [Math.floor(seconds / 3600), Math.floor(seconds % 3600 / 60), seconds % 60]
    .map(value => String(value).padStart(2, '0')).join(':')
})
function tickCountdown() {
  if (countdownAnchor === null) { countdownSeconds.value = null; return }
  countdownSeconds.value = Math.max(0, Math.ceil(countdownAnchor.seconds - (performance.now() - countdownAnchor.monotonic) / 1000))
}
function setQuota(value) {
  quota.value = value
  countdownAnchor = typeof value?.seconds_until_reset === 'number' ? { seconds: value.seconds_until_reset, monotonic: performance.now() } : null
  tickCountdown()
}

async function api(path, data, method = data === undefined ? 'GET' : 'POST', key, options = {}) {
  const headers = { 'Content-Type': 'application/json' }
  const fingerprint = JSON.stringify([path, data])
  if (method === 'POST') {
    if (!key && !requestKeys.has(fingerprint)) requestKeys.set(fingerprint, requestId())
    headers['Idempotency-Key'] = key || requestKeys.get(fingerprint)
  }
  const identity = user.value
  const response = await sessionFetch(path, { method, headers, signal: options.signal, body: data === undefined ? undefined : JSON.stringify(data) }, options.slot)
  const result = await response.json()
  if (identity !== user.value && !path.startsWith('/auth/')) throw new Error('登录状态已变更')
  if (!response.ok) { const err = new Error(result.error?.message || '请求失败'); err.status = response.status; throw err }
  if (method === 'POST') requestKeys.delete(fingerprint)
  return result
}
async function act(fn) {
  busy.value = true; error.value = ''; message.value = ''
  try { await fn() } catch (e) { error.value = e.message } finally { busy.value = false }
}
function refreshInBackground() {
  refresh().catch(e => { if (user.value) error.value = e.message })
}
async function refresh() {
  if (!user.value) return
  orders.value = await api('/orders')
  if (user.value.role === 'customer') {
    try { setQuota(await api('/quota')) }
    catch { setQuota(null) }
    unreadSupport.value = (await api('/support/unread')).orders
    if (supportOrder.value) await loadSupport(supportOrder.value.id, true)
  }
  if (detail.value) await select(detail.value.id)
  if (user.value.role === 'boss') {
    [monitor.value, human.value] = await Promise.all([api('/admin/monitor'), api('/admin/tasks')])
  }
}
async function select(id) {
  const version = ++selectionVersion
  const [d, r, e] = await Promise.all([api(`/orders/${id}`), api(`/orders/${id}/reports`), api(`/orders/${id}/events`)])
  if (version !== selectionVersion) return
  if (detail.value?.id !== d.id || detail.value?.revision !== d.revision ||
      detail.value?.requests_constraints !== d.requests_constraints) {
    constraintEdit.value = d.requests_constraints ? { id: d.id, revision: d.revision } : null
    constraintsText.value = ''
  }
  detail.value = d; reports.value = r; events.value = e
}
function reportProgress(order) {
  if (order.status === 'awaiting_input') return '等待您回答上方问题，提交后继续处理。'
  if (order.status === 'needs_human') return '生成遇到问题，已转交老板处理。'
  const task = order.tasks.filter(item => item.revision === order.revision).at(-1)
  return '正在处理：' + (stages[task?.stage] || '准备') + '阶段。'
}
function customerNotice(order, rows, history) {
  if (order.consultation_mode === 'free' && order.status === 'approved' && rows[0]?.downloadable) return '您的免费咨询回答已生成。'
  const latest = [...history].reverse().find(e => e.revision === order.revision && ['approve', 'reject'].includes(e.kind))
  if (!latest) return ''
  if (latest.kind === 'approve' && order.status === 'approved' && rows[0]?.downloadable && latest.result === `report_v${rows[0].version}`) return '您的方案已出炉，请您审阅。'
  if (latest.kind === 'reject' && order.status !== 'approved') return '您的方案正在改进，请您耐心等待'
  return ''
}
function setView(next) {
  view.value = next
  history.pushState({ view: next }, '', next === 'home' ? location.pathname : `#/${next}`)
  window.scrollTo({ top: 0, behavior: 'auto' })
}
function goWorkspace() {
  error.value = ''
  if (user.value) setView('workspace')
  else { message.value = '请先登录；如果还没有账户，请先注册客户账户。'; setView('login') }
}
function goHome() { error.value = ''; message.value = ''; setView('home') }
function authProblem() {
  const name = (auth.username || '').trim()
  if (name.length < 3) return '用户名至少 3 位'
  if (name.length > 40) return '用户名最多 40 位'
  if (!/^[A-Za-z0-9_-]+$/.test(name)) return '用户名只能包含字母、数字、下划线、横线'
  if (!auth.password) return '请填写密码'
  if (auth.password.length < 8) return '密码不少于 8 位'
  if (auth.password.length > 128) return '密码最多 128 位'
  return ''
}
async function registerAndLogin() {
  const problem = authProblem()
  if (problem) { error.value = problem; return }
  await act(async () => { await api('/auth/register', auth); await login() })
}
async function login() {
  const slot = requestId()
  try {
    user.value = await api('/auth/login', auth, 'POST', undefined, { slot })
    saveSession(slot)
  }
  catch (e) { if (e.status === 401) e.message = '用户名或密码不正确。如果还没有账户，请先注册客户账户。'; throw e }
  message.value = ''
  const saved = savedCheckout()
  if (saved && saved.owner === user.value.username && user.value.role === 'customer') {
    setView('payment')
    restoreView()
  } else {
    clearCheckout()
    setView('workspace')
  }
  refreshInBackground()
}
async function logout() { await api('/auth/logout', {}); clearCheckout(); clearUser(); goHome() }
function expired() {
  if (!user.value) return
  clearUser()
  setView('login')
  message.value = '登录已过期，请重新登录。'
}
function clearUser() { selectionVersion++; monitor.value = null; human.value = []; events.value = []; user.value = null; detail.value = null; orders.value = []; reports.value = []; supportPicker.value = false; supportOrder.value = null; supportMessages.value = []; unreadSupport.value = []; setQuota(null); requestKeys.clear() }
function savedCheckout() {
  try { return JSON.parse(sessionStorage.getItem(checkoutStorage) || 'null') }
  catch { clearCheckout(); return null }
}
function restoreView() {
  if (location.hash === '#/payment') {
    const saved = savedCheckout()
    if (saved && user.value?.role === 'customer' && saved.owner === user.value.username) {
      // An older submitted draft must replay exactly the body associated with its key.
      if (!saved.submitted) saved.payment_flow = 'qr_acknowledged'
      checkout.value = saved
      Object.assign(form, saved.order)
      view.value = 'payment'
    } else {
      if (user.value) clearCheckout()
      view.value = user.value ? 'workspace' : 'login'
      history.replaceState(null, '', '#/' + view.value)
    }
    return
  }
  const requested = location.hash === '#/workspace' ? 'workspace' : location.hash === '#/login' ? 'login' : 'home'
  if (requested === 'home' && view.value === 'login') message.value = ''
  if (requested === 'workspace' && !user.value) {
    view.value = 'login'
    message.value = '请先登录；如果还没有账户，请先注册客户账户。'
  } else view.value = requested === 'login' && user.value ? 'workspace' : requested
  const chapter = location.hash.slice(1)
  if (['workflow', 'knowledge', 'services'].includes(chapter)) {
    nextTick(() => document.getElementById(chapter)?.scrollIntoView())
  }
}
function clearCheckout() {
  checkout.value = null
  sessionStorage.removeItem(checkoutStorage)
}
async function create() {
  if (form.consultation_mode === 'paid') {
    const saved = savedCheckout()
    if (saved?.submitted && saved.owner === user.value.username) {
      setView('payment')
      restoreView()
      return
    }
    checkout.value = { owner: user.value.username, order: { ...form }, key: requestId(), payment_flow: 'qr_acknowledged' }
    sessionStorage.setItem(checkoutStorage, JSON.stringify(checkout.value))
    setView('payment')
    return
  }
  const result = await api('/orders', form)
  await select(result.id)
  await refresh()
}
function savePaymentMethod(method) {
  if (!checkout.value || checkout.value.submitted) return
  error.value = ''
  checkout.value.method = method
  if (method) checkout.value.payment_flow = 'qr_acknowledged'
  sessionStorage.setItem(checkoutStorage, JSON.stringify(checkout.value))
}
async function confirmPayment() {
  const draft = checkout.value
  if (!draft || draft.owner !== user.value?.username) throw new Error('请用创建订单的客户账号重新进入付款页。')
  if (!draft.method) throw new Error('请先选择支付方式。')
  const body = { ...draft.order, payment_method: draft.method }
  if (draft.payment_flow) body.payment_flow = draft.payment_flow
  draft.submitted = true
  sessionStorage.setItem(checkoutStorage, JSON.stringify(draft))
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), 15000)
  let result
  try {
    result = await api('/orders', body, 'POST', draft.key, { signal: controller.signal })
  } catch (e) {
    if (e.status && e.status < 500) {
      if (checkout.value === draft && ![401, 409].includes(e.status)) {
        draft.submitted = false
        sessionStorage.setItem(checkoutStorage, JSON.stringify(draft))
      }
      throw e
    }
    throw new Error('尚未收到订单确认。连接恢复后请点「重试确认」，系统会核对同一笔订单。')
  } finally { clearTimeout(timeout) }
  clearCheckout()
  detail.value = null
  setView('workspace')
  message.value = `付费咨询订单 #${result.id} 已创建。`
  select(result.id)
    .catch(() => { error.value = '订单已创建，详情暂未加载。可从订单列表重新打开。' })
    .finally(refreshInBackground)
}
async function cancelOrder(order) {
  await api(`/orders/${order.id}/cancel`, {})
  selectionVersion++
  if (detail.value?.id === order.id) { detail.value = null; reports.value = []; events.value = [] }
  await refresh()
}
async function askCancel(order) {
  cancelTarget.value = order
  await nextTick()
  cancelNoButton.value?.focus()
}
function closeCancel() { if (!busy.value) cancelTarget.value = null }
async function confirmCancel() {
  if (!cancelTarget.value) return
  await act(async () => { await cancelOrder(cancelTarget.value); cancelTarget.value = null })
}
async function togglePin(order) {
  await api(`/orders/${order.id}/pin`, { pinned: !order.pinned })
  await refresh()
}
async function loadSupport(id, markRead = false) {
  const result = await api(`/orders/${id}/support`)
  if (supportOrder.value?.id !== id) return
  supportMessages.value = result.messages
  if (markRead && result.unread_count && result.messages.length) {
    await api(`/orders/${id}/support/read`, { through_id: result.messages[result.messages.length - 1].id })
    unreadSupport.value = (await api('/support/unread')).orders
  }
}
async function openSupport(order) {
  supportPicker.value = false
  supportOrder.value = order
  supportMessages.value = []
  supportDraft.value = ''
  await loadSupport(order.id, true)
}
async function goSupport() {
  if (!user.value) {
    message.value = '请先登录；如果还没有账户，请先注册客户账户。'
    setView('login')
    return
  }
  setView('workspace')
  if (user.value.role === 'boss') { bossSupportRequest.value++; return }
  await refresh()
  supportOrder.value = null
  supportPicker.value = true
}
async function sendSupport() {
  const content = supportDraft.value.trim()
  if (!content || !supportOrder.value) return
  const id = supportOrder.value.id
  await api(`/orders/${id}/support`, { content })
  supportDraft.value = ''
  await loadSupport(id, true)
}
async function addRequirements() { await api(`/orders/${detail.value.id}/requirements`, { content: supplement.value }); await refresh() }
async function retryFree() { await api(`/orders/${detail.value.id}/retry-free`, {}); await refresh() }
async function confirmConstraints() {
  const constraints = constraintsText.value.split('\n').map(s => s.trim()).filter(Boolean)
  await api(`/orders/${detail.value.id}/constraints`, { revision: detail.value.revision, constraints })
  constraintEdit.value = null
  constraintsText.value = ''
  await refresh()
}
function editConstraints() {
  constraintEdit.value = { id: detail.value.id, revision: detail.value.revision }
  constraintsText.value = (detail.value.confirmed_constraints ?? []).join('\n')
}
async function review(decision) {
  const report = reports.value[0]
  await api(`/orders/${detail.value.id}/review`, { version: report.version, sha256: report.sha256, decision, comment: comment.value })
  await refresh()
}
async function retry(task) { await api(`/admin/tasks/${task.id}/retry`, { content: comment.value || '人工检查后重试当前阶段' }); await refresh() }
onMounted(async () => {
  reduceMotion.addEventListener('change', followMotionPreference)
  window.addEventListener('zhanxun-session-expired', expired)
  if (hasSavedSession()) {
    try { user.value = await api('/auth/me') }
    catch (e) { if (e.status !== 401) error.value = '暂时无法连接工作台，请稍后刷新重试。' }
  }
  sessionLoading.value = false
  restoreView()
  refreshInBackground()
  window.addEventListener('popstate', restoreView)
  timer = setInterval(() => { if (!busy.value) refresh().catch(e => { error.value = e.message }) }, 2500)
  countdownTimer = setInterval(tickCountdown, 1000)
})
onUnmounted(() => { reduceMotion.removeEventListener('change', followMotionPreference); window.removeEventListener('zhanxun-session-expired', expired); clearInterval(timer); clearInterval(countdownTimer); window.removeEventListener('popstate', restoreView) })
</script>

<template>
  <a href="#main-content" class="skip-link" @click.prevent="mainContent?.focus()">跳到主要内容</a>
  <NeonWaveBackground :class="{ 'ground-quiet': view !== 'home' }" />
  <SiteHeader :view="view" :user="user" :busy="busy" :paused="motionPaused" :unread="!!unreadSupport.length"
    @home="goHome" @services="showServices" @workspace="goWorkspace" @support="act(goSupport)" @logout="act(logout)" @motion="toggleMotion" />
  <main id="main-content" ref="mainContent" tabindex="-1" class="app-main" :class="view === 'home' ? 'home-main' : 'work-main'">
    <p v-if="error && view !== 'payment'" role="alert" class="error page-message">{{ error }}</p>
    <p v-if="message && view !== 'login'" role="status" class="success page-message">{{ message }}</p>
    <HomeLanding v-if="view === 'home'" :motion-paused="motionPaused" @start="goWorkspace" @support="act(goSupport)" />
    <p v-else-if="sessionLoading" class="session-loading" role="status">正在打开工作台…</p>
    <div v-else-if="!user && view === 'login'" class="auth-layout">
      <aside class="auth-intro">
        <span class="auth-mark" aria-hidden="true"><BrandFeather :size="52" /></span>
        <h1>你的咨询<br><em>工作台。</em></h1>
        <p>提交项目需求、跟进咨询进度，在这里查看和下载你的报告。</p>
      </aside>
      <section class="login">
        <h2>登录工作台</h2>
        <p>使用客户或老板账号登录。首次使用可填写用户名和密码，注册客户账号。</p>
        <form @submit.prevent="act(login)">
          <label>用户名
            <input v-model="auth.username" required minlength="3" maxlength="40"
                   pattern="[A-Za-z0-9_-]+" placeholder="3–40 位，字母、数字、下划线、横线"
                   title="用户名 3–40 位，只能包含字母、数字、下划线、横线"
                   autocomplete="username">
          </label>
          <label>密码
            <input v-model="auth.password" type="password" required minlength="8" maxlength="128"
                   placeholder="不少于 8 位" title="密码不少于 8 位"
                   autocomplete="current-password">
          </label>
          <p class="auth-hint" style="margin:-4px 0 14px;font-size:13px;line-height:1.7;opacity:.72">
            用户名 3–40 位，只能包含字母、数字、下划线、横线；密码不少于 8 位。
          </p>
          <button type="submit" :disabled="busy">登录</button>
          <button type="button" class="secondary" :disabled="busy" @click="registerAndLogin">注册客户并登录</button>
        </form>
        <p v-if="message && !message.startsWith('请先登录')" role="status" class="success">{{message}}</p>
      </section>
    </div>
    <PaymentCheckout v-else-if="view === 'payment' && checkout" :checkout="checkout" :busy="busy" :error="error"
                     @method="savePaymentMethod" @confirm="!busy && act(confirmPayment)" @back="clearCheckout(); goWorkspace()" />
    <BossWorkspace v-else-if="user && view === 'workspace' && user.role === 'boss'" :orders="orders" :support-request="bossSupportRequest" :manual-tasks="human" @refresh="refresh().catch(e => { error = e.message })" />
    <div v-else-if="user && view === 'workspace'" class="customer-workspace">
      <h1>{{ detail?.consultation_mode === 'paid' ? '付费咨询工作台' : '我的咨询订单' }}</h1>
      <section v-if="user.role === 'boss' && monitor">
        <h2>运行监控</h2><div class="stats"><span>API 内存 <b>{{ monitor.api_memory_mb }} MB</b></span><span>Worker 停领水位 <b>{{ monitor.worker_limit_mb }} MB</b></span><span>过期租约 <b>{{ monitor.expired_leases }}</b></span></div>
        <p>队列：{{ monitor.tasks }} · 每 2.5 秒刷新</p><p>公开知识快照：{{ monitor.knowledge[0]?.commit_sha || '尚未采集，可运行 README 中的采集命令' }}</p>
        <p v-if="!monitor.workers.length" class="error">未检测到活跃 Worker，请启动独立 Worker。</p><p v-for="w in monitor.workers" :key="w.pid">Worker {{ w.pid }} · 实测内存 {{ w.memory_mb.toFixed(1) }} MB / {{ w.limit_mb }} MB · {{ w.paused ? '达到水位，暂停领取' : '运行中' }}</p>
        <h3>人工任务（{{ human.length }}）</h3><p v-if="!human.length">暂无人工任务</p>
        <div v-for="task in human" :key="task.id" class="row"><span>订单 #{{ task.order_id }} / {{ stages[task.stage] }} / {{ task.error }}</span><button :disabled="busy" @click="act(() => retry(task))">人工重试</button></div>
        <p class="muted">人工重试使用下方审核意见；返工超限不会自动清零，可由客户补充新需求重新开始。</p>
      </section>
      <details v-if="user.role === 'customer'" open><summary data-no-ripple>发起咨询</summary><form class="grid" @submit.prevent="act(create)">
        <fieldset class="consultation-mode wide"><legend>选择咨询模式</legend><label><input v-model="form.consultation_mode" type="radio" value="free"><span><b>免费模式</b><small>通用资讯、方案优缺点与通用示例<br>今日剩余 {{ quota?.remaining ?? '—' }} / {{ quota?.limit ?? 3 }} 次 · 距北京时间零点 {{ countdownText }}</small></span></label><label><input v-model="form.consultation_mode" type="radio" value="paid"><span><b>付费模式 · ¥3 / 次</b><small>结合项目条件分析两套方案，给出可复核依据和验证计划<br>选择支付方式后扫码确认，即可进入付费咨询工作台</small></span></label><p>发起一次免费咨询计一次；回答本次咨询的补充问题不重复计次。</p></fieldset>
        <label>客户名称<input v-model="form.customer" required maxlength="100"></label><label>预算（元，模拟）<input v-model.number="form.budget" type="number" min="0" required></label>
        <label>技术能力<input v-model="form.ability" required></label><label>周期<input v-model="form.timeline" required></label>
        <label class="wide">目标<textarea v-model="form.goal" required></textarea></label>
        <button :disabled="busy || (form.consultation_mode === 'free' && (!quota || quota.remaining === 0))">{{ form.consultation_mode === 'free' ? '提交免费咨询' : '创建 ¥3 付费咨询' }}</button>
      </form></details>
      <div class="columns">
        <section><h2>订单列表</h2><p v-if="!visibleOrders.length">暂无订单</p><div v-for="order in visibleOrders" :key="order.id" class="order-card" :data-status="order.status"><button class="order" :class="{ selected: detail?.id === order.id }" @click="act(() => select(order.id))"><b>{{ order.pinned ? '📌 ' : '' }}#{{ order.id }} {{ order.customer }}</b><span>{{ order.goal }}</span><span v-if="order.customer_notice === 'improving'">您的方案正在改进，请您耐心等待</span><span v-else-if="order.customer_notice === 'approved'">您的方案已出炉，请您审阅。</span><small>{{ order.consultation_mode === 'free' ? '免费咨询' : order.payment_flow === 'qr_acknowledged' ? '¥3 扫码咨询 · 到账待核实' : order.consultation_mode === 'paid' ? '¥3 模拟付费' : '历史模拟咨询' }} · {{ labels[order.status] || order.status }} · 需求 v{{ order.revision }}</small></button><div class="order-controls"><button type="button" class="secondary support-trigger" :disabled="busy" @click="act(() => openSupport(order))">客服<span v-if="unreadSupport.includes(order.id)" class="unread-dot" aria-label="有未读消息"></span></button><button type="button" class="secondary" :disabled="busy" @click="act(() => togglePin(order))">{{ order.pinned ? '取消置顶' : '置顶' }}</button><button v-if="order.status !== 'approved' && order.status !== 'delivered'" type="button" class="secondary" :disabled="busy" @click="askCancel(order)">撤销</button></div></div></section>
        <section v-if="detail"><h2>订单 #{{ detail.id }} <small>{{ labels[detail.status] }}</small></h2><p>需求 v{{ detail.revision }} · 已返工 {{ detail.reworks }}/3 轮 · 预算 {{ detail.budget }} 元（模拟）</p><p v-if="customerNotice(detail, reports, events)" class="notice" role="status">{{ customerNotice(detail, reports, events) }}</p>
          <div v-if="detail.questions.length" class="notice"><b>请补充以下信息</b><p v-for="q in detail.questions" :key="q">{{ q }}</p></div>
          <template v-if="user.role === 'customer' && detail.status !== 'cancelled'">
            <form v-if="editingConstraints" @submit.prevent="act(confirmConstraints)">
              <p class="notice">修改后点确认，将按新约束重新生成方案。</p>
              <label>请填写必须满足的硬约束，每行一条；确实没有时可留空<textarea v-model="constraintsText" rows="5" maxlength="4000"></textarea></label>
              <button :disabled="busy">确认硬约束并继续</button>
              <button type="button" class="secondary" :disabled="busy" @click="constraintEdit = null">取消修改</button>
            </form>
            <button v-else-if="detail.requests_constraints || detail.confirmed_constraints != null" class="secondary" :disabled="busy" @click="editConstraints">{{ detail.requests_constraints ? '填写硬约束' : '更改硬约束' }}</button>
          </template>
          <form v-if="user.role === 'customer'" @submit.prevent="act(addRequirements)"><label>补充需求（提交后重新计算）<textarea v-model="supplement" required maxlength="4000"></textarea></label><button :disabled="busy">提交补充</button></form>
          <h3>{{ detail.consultation_mode === 'free' ? '免费回答' : '报告' }}</h3><template v-if="!reports.some(report => report.revision === detail.revision) || (detail.status === 'failed' && detail.consultation_mode === 'free')"><p v-if="detail.status === 'failed'" class="error">{{ detail.consultation_mode === 'free' ? '回答暂时生成失败，请重试。重试不会扣除新的免费次数。' : '报告暂时生成失败，请联系管理员。' }}</p><p v-else-if="detail.status === 'cancelled'" class="muted">该订单已撤销。</p><p v-else class="muted">{{ detail.consultation_mode === 'free' ? '正在为您生成免费回答，请稍候。' : reportProgress(detail) }}</p><button v-if="detail.status === 'failed' && detail.consultation_mode === 'free'" type="button" :disabled="busy" @click="act(retryFree)">重新生成</button></template>
          <div v-for="(report, i) in reports" :key="report.id" class="report"><b>{{ detail.consultation_mode === 'free' ? '免费回答' : '报告' }} v{{ report.version }} / 需求 v{{ report.revision }}</b><p class="hash">SHA-256：{{ report.sha256 }}</p><pre v-if="report.content && detail.consultation_mode === 'free'">{{ report.content }}</pre><details v-else-if="report.content"><summary>查看报告正文</summary><pre>{{ report.content }}</pre></details><button v-if="user.role === 'customer' && report.shared_consent" type="button" class="secondary" :disabled="busy" @click="act(async () => { await api(`/orders/${detail.id}/reports/${report.id}/withdraw`, {}); await refresh() })">撤回此版本匿名共享授权</button><a v-if="report.downloadable" :href="downloadUrl(detail.id)">下载 Markdown 报告</a><p v-else class="muted">{{ i || report.revision !== detail.revision ? '历史版本，不能下载' : '待当前版本审批' }}</p></div>
          <div v-if="user.role === 'boss'"><label>审核 / 人工处理意见<textarea v-model="comment" maxlength="4000"></textarea></label><div v-if="detail.status === 'pending_approval' && reports.length"><button :disabled="busy" @click="act(() => review('approve'))">批准当前版本</button><button class="secondary" :disabled="busy || !comment.trim()" @click="act(() => review('reject'))">驳回并重新审核</button></div></div>
          <form v-if="user.role === 'customer' && detail.status === 'approved'" @submit.prevent="act(async () => { await api(`/orders/${detail.id}/feedback`, { ...feedback, report_id: reports[0].id }); message = '反馈已保存'; await refresh() })"><h3>反馈与授权</h3><label>评分<select v-model.number="feedback.rating"><option v-for="n in 5" :key="n" :value="n">{{ n }} 分</option></select></label><label>授权范围<select v-model="feedback.scope"><option value="private">仅本人历史案例可参考</option><option value="anonymized_share">允许匿名经验共享</option></select></label><label>意见<textarea v-model="feedback.comment"></textarea></label><button :disabled="busy">提交反馈</button></form>
        </section><section v-else class="muted">选择订单查看进度、报告和事件。</section>
      </div>
    </div>
  </main>
  <div v-if="supportPicker" class="confirm-overlay" @click.self="supportPicker = false" @keydown.esc.stop="supportPicker = false"><section class="support-dialog" role="dialog" aria-modal="true" aria-labelledby="support-picker-title"><div class="support-header"><h2 id="support-picker-title">选择需要帮助的订单</h2><button type="button" class="ghost" @click="supportPicker = false" aria-label="关闭订单选择">✕</button></div><p v-if="!visibleOrders.length" class="muted">您还没有订单。请先发起咨询，再联系订单客服。</p><button v-for="order in visibleOrders" :key="order.id" type="button" class="order" @click="act(() => openSupport(order))"><b>#{{ order.id }} {{ order.customer }}</b><span>{{ order.goal }}</span><small v-if="unreadSupport.includes(order.id)">有未读客服消息</small></button></section></div>
  <div v-if="supportOrder" class="confirm-overlay" @click.self="supportOrder = null" @keydown.esc.stop="supportOrder = null"><section class="support-dialog" role="dialog" aria-modal="true" aria-labelledby="support-title"><div class="support-header"><div><span class="section-kicker">CUSTOMER SUPPORT</span><h2 id="support-title">订单 #{{ supportOrder.id }} · 客服</h2></div><button type="button" class="ghost" @click="supportOrder = null" aria-label="关闭客服">✕</button></div><div class="support-messages" aria-live="polite"><p v-if="!supportMessages.length" class="muted">请描述您遇到的问题，消息会发送给老板处理。</p><div v-for="item in supportMessages" :key="item.id" class="support-message" :class="item.sender"><small>{{ item.sender === 'boss' ? '老板' : '我' }}</small><p>{{ item.content }}</p></div></div><form @submit.prevent="act(sendSupport)"><label>留言（最多 100 字）<textarea v-model="supportDraft" maxlength="100" placeholder="请输入您的问题" required></textarea></label><div class="support-send"><span>{{ supportDraft.length }}/100</span><button type="submit" :disabled="busy || !supportDraft.trim()">发送</button></div></form><p v-if="error" class="error" role="alert">{{ error }}</p></section></div>
  <div v-if="cancelTarget" class="confirm-overlay" @click.self="closeCancel" @keydown.esc.stop="closeCancel"><div class="confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="cancel-title"><h2 id="cancel-title">您确定要删除该订单吗？</h2><div class="confirm-actions"><button type="button" class="confirm-yes" :disabled="busy" @click="confirmCancel">是</button><button ref="cancelNoButton" type="button" class="confirm-no" :disabled="busy" @click="closeCancel">否</button></div><p v-if="error" class="error" role="alert">{{ error }}</p></div></div>
  <footer class="site-footer"><div class="wrap"><div class="footer-inner">
    <a href="#top" class="footer-brand" @click.prevent="goHome"><BrandFeather :size="26" />栈讯 <span>ZHANXUN</span></a>
    <span class="footer-product">AI 技术咨询工作室</span>
    <a class="footer-link" href="#services" @click.prevent="showServices">咨询服务</a>
    <a class="footer-link" href="#/workspace" @click.prevent="goWorkspace">进入工作台 ↗</a>
  </div></div></footer>
</template>

