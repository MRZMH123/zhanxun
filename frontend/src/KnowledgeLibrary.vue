<script setup>
import { ref, onMounted, onUnmounted } from 'vue'

const props = defineProps({ api: {type: Function, required: true} })
const tab = ref('历史案例'), data = ref(null), error = ref(''), busy = ref(false)
const editing = ref(null), draft = ref({}), orderId = ref(''), traces = ref(null)
const searchedOrder = ref(null), original = ref(null)
const stages = { requirement:'需求', research:'研究', architecture:'架构', review:'审核' }
const date = value => value ? new Date(value*1000).toLocaleString('zh-CN') : '等待首次运行'
let timer
async function refresh() { data.value = await props.api('/admin/library') }
async function act(fn) {
  if (busy.value) return
  busy.value = true; error.value = ''
  try { await fn() } catch(e) { error.value=e.message } finally { busy.value=false }
}
function edit(item) {
  editing.value=item.report_id
  draft.value=item.public_summary ? {...item.public_summary} : Object.fromEntries(Object.keys(item.summary).map(k=>[k,'']))
}
async function review(item, useful, publish=false) {
  await props.api('/admin/library/cases/'+item.report_id,{useful,public_summary:publish?draft.value:null})
  editing.value=null
  await refresh()
}
async function lookup() {
  traces.value=null
  const id=Number(orderId.value)
  traces.value=await props.api('/admin/library/orders/'+id)
  searchedOrder.value=id
}
onMounted(() => {
  act(refresh)
  timer=setInterval(()=>{ if(tab.value==='采集记录' && !busy.value) refresh().catch(e=>error.value=e.message) },15000)
})
onUnmounted(()=>clearInterval(timer))
</script>

<template>
  <section class="library"><div class="workspace-page-title"><h1>技术参考仓库</h1><p class="muted">管理报告案例、技术来源和订单检索记录。</p></div>
    <div class="library-tabs" role="group" aria-label="仓库分类"><button v-for="name in ['历史案例','GitHub 技术资料','采集记录']" :key="name" type="button" :class="{secondary:tab!==name}" :aria-pressed="tab===name" @click="tab=name">{{ name }}</button>
      <button type="button" class="secondary library-refresh" :disabled="busy" @click="act(refresh)">刷新</button></div>
    <form class="library-trace" @submit.prevent="act(lookup)"><h2>订单检索记录</h2><div class="trace-query">
      <label>订单号<input v-model="orderId" type="number" min="1" required></label><button :disabled="busy">查看检索记录</button></div>
      <p v-if="traces && !traces.length">该订单暂无检索记录。</p>
      <p v-for="row in traces" :key="row.task_id+'-'+row.attempt">#{{ searchedOrder }} · 需求 v{{row.revision}} · {{stages[row.stage]}} · 第 {{row.attempt}} 次<br>命中：{{ row.hits.join('、') || '无' }}<br>引用：{{ row.citations.join('、') || '无' }}</p>
    </form>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="!data" role="status">正在读取仓库…</p>
    <template v-else-if="tab==='历史案例'">
      <p>已归档 {{ data.cases.length }} 个交付版本。客户授权后，可发布供其他订单参考的脱敏摘要。</p>
      <p v-for="entry in data.archive_queue" :key="entry.report_id">报告 {{ entry.report_id }} 等待归档 {{ entry.error }}</p>
      <article v-for="item in data.cases" :key="item.report_id" class="boss-panel library-entry">
        <h3><span class="record-id">#{{ item.order_id }}</span> {{ item.customer }} <small>报告 v{{ item.version }}</small></h3>
        <p class="entry-status"><span :class="{'is-ready':item.useful}">{{ item.useful?'可供本客户参考':'待参考价值审核' }}</span><span>{{ item.public_summary?'已发布匿名摘要':item.consent?'已授权匿名共享':'仅客户私有' }}</span></p>
        <button type="button" class="secondary" :disabled="busy" @click="act(async()=>{original=original?.id===item.report_id?null:{id:item.report_id,...await api('/admin/library/cases/'+item.report_id+'/original')}})">{{original?.id===item.report_id?'收起原文':'查看已交付原文'}}</button>
        <pre v-if="original?.id===item.report_id" class="boss-report">{{original.content}}</pre>
        <details><summary>查看本客户案例摘要</summary><dl><template v-for="(v,k) in item.summary" :key="k"><dt>{{ k }}</dt><dd>{{ v }}</dd></template></dl></details>
        <div class="actions"><button class="secondary" :disabled="busy" @click="act(()=>review(item,!item.useful))">{{ item.useful?'停止参考':'标记可作参考' }}</button>
          <button v-if="item.consent" :disabled="busy" @click="edit(item)">审核脱敏摘要</button></div>
        <form v-if="editing===item.report_id" @submit.prevent="act(()=>review(item,true,true))">
          <p>只保留可复用的技术经验。移除姓名、联系方式、客户或订单标识、内部意见及可识别项目的细节。</p>
          <label v-for="(_,key) in draft" :key="key">{{ key }}<textarea v-model.trim="draft[key]" required maxlength="700"/></label>
          <button :disabled="busy">确认脱敏并发布</button><button type="button" class="secondary" @click="editing=null">取消</button>
        </form>
      </article>
    </template>
    <template v-else-if="tab==='GitHub 技术资料'">
      <p v-if="!data.sources.length">暂无候选项目。可在采集记录中查看首次发现结果。</p>
      <article v-for="src in data.sources" :key="src.repo" class="boss-panel library-source">
        <h3><a :href="'https://github.com/'+src.repo" target="_blank" rel="noreferrer">{{ src.repo }}</a></h3><p>{{ src.description }}</p>
        <p>发现主题：{{ src.topic }} · 最近更新：{{ src.updated_at }} · 许可证：{{ src.license }}</p>
        <p v-if="src.approved">{{ src.head ? src.kind+' · '+src.ref+' · '+src.head : '已确认，等待采集版本' }}</p>
        <details v-if="src.files.length"><summary>查看 {{ src.files.length }} 个来源文件</summary><ul><li v-for="file in src.files" :key="file.path"><a :href="'https://github.com/'+src.repo+'/blob/'+src.head+'/'+file.path" target="_blank" rel="noreferrer">{{file.path}}</a><p v-for="(value,key) in file.facts" :key="key">{{key}}：{{value}}</p></li></ul></details>
        <button v-if="!src.approved" :disabled="busy" @click="act(async()=>{await api('/admin/library/sources',{repo:src.repo});await refresh()})">确认跟踪</button>
      </article>
    </template>
    <template v-else>
      <p>下次采集：{{ date(data.schedule.due) }}</p>
      <details v-for="run in data.runs" :key="run.id" class="boss-panel library-run"><summary>{{ date(run.started) }} · {{ run.status }}</summary>
        <p v-for="item in run.results" :key="item.source">{{ item.source }} · {{ item.status }} · {{ item.detail }}</p></details>
    </template>

  </section>
</template>
