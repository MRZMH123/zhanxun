<script setup>
import KnowledgeLibrary from './KnowledgeLibrary.vue'
import { requestId, sessionFetch } from './session.js'
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'

const props = defineProps({ orders: { type: Array, required: true }, supportRequest: { type: Number, default: 0 }, manualTasks: { type: Array, default: () => [] } })
const emit = defineEmits(['refresh'])
const section = ref('overview'), data = ref(null), selected = ref(null), reports = ref([])
if (props.supportRequest) section.value = 'support'
watch(() => props.supportRequest, () => { if (props.supportRequest) section.value = 'support' })
const comment = ref(''), error = ref(''), message = ref(''), busy = ref(false)
const tickets = ref([]), ticket = ref(null), ticketMessages = ref([]), reply = ref(''), creditCount = ref(1)
const ticketOrder = computed(() => props.orders.find(order => order.id === ticket.value?.order_id))
const canSimulateRefund = computed(() => ticketOrder.value?.consultation_mode === 'paid'
  && ticketOrder.value.is_simulated && ticketOrder.value.payment_flow !== 'qr_acknowledged')
const pending = computed(() => props.orders.filter(order => order.status === 'pending_approval'))
const todayOrders = computed(() => data.value ? props.orders.filter(order => order.created_at >= data.value.today.start_unix && order.created_at < data.value.today.start_unix + 86400) : [])
const tokensTotal = computed(() => data.value?.tokens.input_tokens == null || data.value?.tokens.output_tokens == null ? null : data.value.tokens.input_tokens + data.value.tokens.output_tokens)
const links = [{id:'overview',label:'经营概览'}, {id:'proposals',label:'提案审核'}, {id:'customers',label:'客户'}, {id:'support',label:'客服'}, {id:'repository',label:'仓库'}]
const loadingReport = ref(false)
let timer, selectVersion = 0
const requestKeys = new Map()

function orderModeLabel(order) {
  if (order.payment_flow === 'qr_acknowledged') return '扫码订单 · 到账待核实'
  if (order.consultation_mode === 'free') return '免费咨询'
  if (order.consultation_mode === 'paid') return order.is_simulated ? '模拟付费' : '付费咨询'
  return '历史订单'
}
const todayQrAmount = computed(() => {
  const cents = data.value?.today.qr_amount_cents
  return cents == null ? '—' : '¥' + (cents / 100).toFixed(2)
})

async function api(path, body) {
  const opts = { credentials: 'same-origin' }
  if (body !== undefined) {
    opts.method = 'POST'
    const fingerprint = JSON.stringify([path, body])
    if (!requestKeys.has(fingerprint)) requestKeys.set(fingerprint, requestId())
    opts.headers = { 'Content-Type': 'application/json', 'Idempotency-Key': requestKeys.get(fingerprint) }
    opts.body = JSON.stringify(body)
  }
  const response = await sessionFetch(path, opts)
  const result = await response.json()
  if (!response.ok) {
    const failure = new Error(result.error?.message || '请求失败')
    failure.status = response.status
    throw failure
  }
  if (body !== undefined) requestKeys.delete(JSON.stringify([path, body]))
  return result
}
async function refreshDashboard() { data.value = await api('/admin/dashboard') }
watch(() => props.orders.length, () => refreshDashboard().catch(e => { error.value = e.message }))
async function refreshTickets() { tickets.value = await api('/support/tickets') }
async function openTicket(item) {
  ticket.value = item; ticketMessages.value = []; reply.value = ''
  await loadTicket(item)
}
async function loadTicket(item) {
  const result = await api(`/orders/${item.order_id}/support`)
  if (ticket.value?.order_id !== item.order_id) return
  ticketMessages.value = result.messages
  if (result.unread_count && result.messages.length) await api(`/orders/${item.order_id}/support/read`, {through_id: result.messages[result.messages.length - 1].id})
  await refreshTickets()
}
async function sendReply() {
  const text = reply.value.trim()
  if (!ticket.value || !text) return
  busy.value = true; error.value = ''
  try { const item = ticket.value; await api(`/orders/${item.order_id}/support`, {content:text}); reply.value = ''; await loadTicket(item) }
  catch (e) { error.value = e.message } finally { busy.value = false }
}
async function supportAction(action) {
  if (!ticket.value) return
  if (action === 'block' && !window.confirm('确认停用该客户账号并使其退出登录？')) return
  busy.value = true; error.value = ''; message.value = ''
  try {
    const result = await api(`/admin/support/${ticket.value.order_id}/${action}`, action === 'credit' ? {count:Number(creditCount.value)} : {})
    message.value = action === 'block' ? '客户账号已停用。' : action === 'credit' ? `已回调 ${result.credited} 次免费额度。` : result.message
    emit('refresh'); await refreshTickets()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function select(order) {
  const version = ++selectVersion
  selected.value = order
  reports.value = []
  comment.value = ''
  loadingReport.value = true
  try {
    const rows = await api(`/orders/${order.id}/reports`)
    if (version === selectVersion) reports.value = rows.filter(report => report.revision === order.revision && report.content)
  } finally {
    if (version === selectVersion) loadingReport.value = false
  }
}
watch([section, () => pending.value.map(order => order.id + '/' + order.revision).join(',')], () => {
  if (section.value !== 'proposals') return
  const current = selected.value
  if (current && pending.value.some(order => order.id === current.id && order.revision === current.revision)) return
  selected.value = null
  reports.value = []
  loadingReport.value = false
  ++selectVersion
  if (pending.value.length) select(pending.value[0]).catch(e => { error.value = e.message })
})
async function decide(decision) {
  if (!selected.value || !reports.value.length) return
  busy.value = true; error.value = ''; message.value = ''
  try {
    const report = reports.value[0]
    await api(`/orders/${selected.value.id}/review`, { version: report.version, sha256: report.sha256, decision, comment: comment.value })
    message.value = decision === 'approve' ? '已批准，客户可查看并下载该版本。' : '已打回，系统将重新处理方案。'
    selected.value = null; reports.value = []
    emit('refresh')
    await refreshDashboard()
  } catch (e) {
    error.value = e.message
    if (e.status === 409) {
      emit('refresh')
      if (selected.value) await select(selected.value).catch(loadError => { error.value = loadError.message })
    }
  }
  finally { busy.value = false }
}
const stageNames = { requirement: '需求分析', research: '技术研究', architecture: '方案架构', review: '方案审核' }
function taskReason(task) {
  const reasons = {
    'invalid structured model output': '模型返回的工作单无法解析，尚未生成报告。可重试当前阶段。',
    'model HTTP error: 401': 'MiMo 拒绝了密钥，请更新 Worker 凭据后重试。',
    'model HTTP error: 403': 'MiMo 拒绝访问，请检查密钥的模型权限。',
    'invalid constraint check': '模型返回的硬约束检查格式有误，可能是候选编号或判定值无效。',
    'missing candidate constraint check': '方案缺少某个候选方案的硬约束检查。',
    'passed constraints require evidence references': '模型判定硬约束通过，但没有提供依据。',
    'unknown constraint evidence reference': '硬约束检查引用了本单资料中不存在的编号。',
    'unresolved hard constraints require revision or human help': '仍有硬约束未通过核验。请补充依据或调整方案后再处理。'
  }
  if (task.error === 'TransientModelError') return '模型服务连接失败或请求超时，已达到自动重试上限。服务恢复后可重试。'
  if (task.validation_error) return reasons[task.validation_error] || task.validation_error
  if (task.last_action === 'rework') return '已达到自动返工次数上限，请先检查返工原因。'
  if (task.error === 'manual_review_required') return '模型请求人工判断，请检查订单条件和阶段结果。'
  return task.error || '当前阶段需要人工处理。'
}
async function retryTask(task) {
  busy.value = true; error.value = ''
  try {
    await api('/admin/tasks/' + task.id + '/retry', { content: '老板已检查，请重试当前阶段' })
    emit('refresh')
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
onMounted(() => {
  refreshDashboard().catch(e => { error.value = e.message })
  refreshTickets().catch(e => { error.value = e.message })
  timer = setInterval(() => { refreshDashboard().catch(() => {}); refreshTickets().catch(() => {}); if (section.value === 'support' && ticket.value) loadTicket(ticket.value).catch(() => {}) }, 10000)
})
onUnmounted(() => clearInterval(timer))
</script>

<template>
  <div class="boss-shell">
    <aside class="boss-sidebar">
      <h2>老板工作台</h2>
      <nav aria-label="老板工作台分类">
        <button v-for="item in links" :key="item.id" type="button"
          :class="{ active: section === item.id }" :aria-current="section === item.id ? 'page' : undefined"
          @click="section = item.id; error = ''; message = ''">
          {{ item.label }} <span v-if="item.id === 'proposals' && pending.length" class="nav-count">{{ pending.length }}</span>
        </button>
      </nav>
    </aside>
    <div class="boss-content">
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <p v-if="message" class="success" role="status">{{ message }}</p>

      <template v-if="section === 'overview'">
        <div class="workspace-page-title">
          <h1>今天的工作室</h1>
          <p class="muted"><time v-if="data?.today.date">{{ data.today.date }} · </time>按北京时间统计</p>
        </div>
        <div class="boss-metrics">
          <article><span>今日客户</span><strong>{{ data?.today.customers ?? '—' }}</strong><small>当日创建订单的客户账户数</small></article>
          <article class="metric-action"><span>待审核提案</span><strong>{{ pending.length }}</strong><button type="button" class="secondary" @click="section = 'proposals'">查看待审报告</button></article>
          <article><span>今日扫码订单</span><strong>{{ data?.today.qr_orders ?? '—' }}</strong><small>订单金额 {{ todayQrAmount }} · 到账待核实</small></article>
        </div>
        <div class="overview-columns">
          <section class="boss-panel overview-orders">
            <div class="panel-title"><h2>今日订单</h2><button type="button" class="secondary" @click="section = 'customers'">查看全部</button></div>
            <p v-if="!todayOrders.length" class="muted">今天暂无客户订单。</p>
            <ul v-else class="overview-order-list">
              <li v-for="order in todayOrders.slice(0,5)" :key="order.id">
                <span class="record-id">#{{ order.id }}</span>
                <div><strong>{{ order.customer }}</strong><p>{{ order.goal }}</p></div>
                <span class="record-mode">{{ orderModeLabel(order) }}</span>
              </li>
            </ul>
          </section>
          <section class="boss-panel"><h2>运营记录</h2><dl class="operations-dl">
            <div><dt>累计已记录 Token</dt><dd>{{ tokensTotal == null ? '暂无记录' : tokensTotal.toLocaleString() }}<small>仅统计已保存用量，非完整账本</small></dd></div>
            <div><dt>今日实际到账</dt><dd>未核验<small>请以收款渠道账单为准</small></dd></div>
            <div><dt>今日模拟订单</dt><dd>{{ data?.today.simulated_orders ?? '—' }}</dd></div>
            <div><dt>今日网站流量</dt><dd>暂无记录<small>当前未接入访问统计</small></dd></div>
          </dl></section>
        </div>
      </template>

      <template v-else-if="section === 'proposals'">
        <div class="workspace-page-title"><h1>待审核提案</h1><p class="muted">同意后客户可查看报告，打回时请填写修改意见。</p></div>
        <div class="boss-grid">
          <div class="boss-panel">
            <h2>审核队列</h2>
            <p v-if="!pending.length && !manualTasks.length" class="muted">目前没有待审核提案。</p>
            <button v-for="order in pending" :key="order.id" class="boss-item" :class="{selected:selected?.id===order.id}" type="button" @click="select(order).catch(e => error = e.message)">
              <strong>#{{ order.id }} {{ order.customer }}</strong><span>{{ order.goal }}</span>
            </button>
            <div v-for="task in manualTasks" :key="task.id" class="manual-task">
              <strong>#{{ task.order_id }} {{ stageNames[task.stage] }}中断</strong><p>{{ taskReason(task) }}</p>
              <details v-if="task.unresolved_checks?.length"><summary>查看未通过或待核实的硬约束（{{ task.unresolved_checks.length }}）</summary>
                <ul><li v-for="(check, i) in task.unresolved_checks" :key="i">{{ check.candidate_id }} · {{ check.constraint }}（{{ check.result === 'fail' ? '未通过' : '待核实' }}）<p>{{ check.reason }}</p></li></ul>
                <p>请客户在原订单「补充需求」中提交相应依据，系统会按新需求重新处理。</p>
              </details>
              <button :disabled="busy" @click="retryTask(task)">重试当前阶段</button>
            </div>
            <p v-for="order in orders.filter(o => o.consultation_mode === 'paid' && ['queued', 'processing', 'awaiting_input'].includes(o.status))" :key="order.id" class="queue-progress">
              <strong>#{{ order.id }} {{ order.customer }}</strong><span>{{ order.status === 'awaiting_input' ? '等待客户确认或补充需求' : order.status === 'queued' ? '排队中' : '报告生成中' }}</span>
            </p>
          </div>
          <div class="boss-panel">
            <template v-if="selected && reports.length">
              <h2>{{ selected.customer }} · 报告 v{{ reports[0].version }}</h2>
              <pre class="boss-report">{{ reports[0].content }}</pre>
              <label>打回意见（不同意时必填）<textarea v-model="comment" maxlength="4000" placeholder="请说明需要调整的地方"></textarea></label>
              <div class="boss-actions"><button :disabled="busy" @click="decide('approve')">同意并交付</button><button class="secondary" :disabled="busy || !comment.trim()" @click="decide('reject')">不同意，打回重做</button></div>
            </template>
            <p v-else-if="loadingReport" role="status">正在加载报告…</p>
            <p v-else-if="selected" role="status">当前需求版本的报告暂未加载。<button type="button" @click="select(selected).catch(e => error = e.message)">重新加载</button></p>
            <p v-else class="muted">报告生成后可在此查看并审批。</p>
          </div>
        </div>
      </template>

      <template v-else-if="section === 'customers'">
        <div class="workspace-page-title"><h1>今日客户</h1><p class="muted">展示今日创建订单的客户。</p></div>
        <div class="boss-panel">
          <p v-if="!todayOrders.length" class="muted">今天暂无客户订单。</p>
          <article v-for="order in todayOrders" :key="order.id" class="boss-client">
            <small class="record-id">订单 #{{ order.id }}</small><div><strong>{{ order.customer }}</strong><p>{{ order.goal }}</p><small class="record-mode">{{ orderModeLabel(order) }}</small></div>
            <button v-if="order.status === 'pending_approval'" type="button" class="secondary" @click="section = 'proposals'; select(order).catch(e => error = e.message)">审阅此报告</button>
          </article>
        </div>
      </template>

      <template v-else-if="section === 'support'">
        <div class="workspace-page-title"><h1>客服工单</h1><p class="muted">查看订单留言、回复客户并处理申请。</p></div>
        <div class="boss-grid">
          <div class="boss-panel">
            <h2>客户留言</h2>
            <p v-if="!tickets.length" class="muted">暂无客服工单。</p>
            <button v-for="item in tickets" :key="item.order_id" type="button" class="boss-item" :class="{selected:ticket?.order_id===item.order_id}" @click="openTicket(item).catch(e => error = e.message)">
              <strong>#{{ item.order_id }} {{ item.customer }} <span v-if="item.unread_count" class="ticket-unread">{{ item.unread_count }} 条未读</span></strong><span>{{ item.last_message }}</span>
            </button>
          </div>
          <div class="boss-panel">
            <template v-if="ticket">
              <h2>订单 #{{ ticket.order_id }} · {{ ticket.customer }}</h2>
              <div class="support-messages"><div v-for="item in ticketMessages" :key="item.id" class="support-message" :class="item.sender"><small>{{ item.sender === 'boss' ? '老板' : '客户' }}</small><p>{{ item.content }}</p></div></div>
              <form @submit.prevent="sendReply">
                <label>与用户沟通（最多100字）<textarea v-model="reply" maxlength="100" required placeholder="输入回复"></textarea></label>
                <div class="support-send"><span>{{ reply.length }}/100</span><button :disabled="busy || !reply.trim()">发送</button></div>
              </form>
              <hr>
              <div class="boss-actions account-actions">
                <label>回调免费次数<select v-model.number="creditCount"><option :value="1">1 次</option><option :value="2">2 次</option><option :value="3">3 次</option></select></label>
                <button type="button" class="secondary" :disabled="busy" @click="supportAction('credit')">确认回调</button>
                <button v-if="canSimulateRefund" type="button" class="secondary" :disabled="busy" @click="supportAction('refund')">模拟退款 ¥3</button>
                <button type="button" class="secondary danger-action" :disabled="busy" @click="supportAction('block')">拉入黑名单</button>
              </div>
              <p class="muted"><template v-if="canSimulateRefund">退款仅作模拟登记。</template>免费次数回调限于今日已使用的次数。</p>
            </template>
            <p v-else class="muted">选择一个工单查看对话。</p>
          </div>
        </div>
      </template>
      <KnowledgeLibrary v-else :api="api" />
    </div>
  </div>
</template>
