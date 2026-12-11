<script setup>
import { computed, ref } from 'vue'

const emit = defineEmits(['start', 'support'])

const stages = [
  {
    name: '需求', title: '先摸清签到现场。',
    description: '两位志愿者只有一天准备，都会用纸笔和表格。先把入口没有网络这件事写进需求。',
    document: '现场需求记录', columns: ['确认项', '现场条件'],
    rows: [['执行人员', '两名志愿者'], ['准备周期', '一天'], ['网络条件', '签到入口离线']],
    note: '待确认：预计多少人在同一时段到场？',
  },
  {
    name: '研究', title: '比较现场可用的办法。',
    description: '把纸质签到、在线表单和离线表格放在一起比较，逐项核对网络和设备要求。',
    document: '候选方案比较', columns: ['做法', '适用条件'],
    rows: [['纸质签到', '可直接离线使用'], ['在线表单', '需要现场联网'], ['离线表格', '入口需配备设备']],
    note: '纸质名单在现有条件下可行，在线表单需要另行核实网络。',
  },
  {
    name: '架构', title: '纸本签到，表格汇总。',
    description: '活动前为每位参与者分配编号。入口只使用一份纸质名单，活动后再按编号录入表格。',
    document: '现场执行清单', columns: ['环节', '执行内容'],
    rows: [['活动前', '打印一份编号名单'], ['入口签到', '核对编号并标记到场'], ['活动后', '录入表格、核对总数']],
    note: '同一编号有两次到场记录时，保留原始记录并交给负责人核对。',
  },
  {
    name: '审核', title: '同一编号能否签两次？',
    description: '让两名志愿者依次用同一编号签到，检查第二次能否发现重复，再安排现场演练。',
    document: '验收演练记录', columns: ['检查场景', '预期结果'],
    rows: [['首次签到', '标记该编号已到场'], ['相同编号再次签到', '提示已签到并核对'], ['汇总人数', '这一编号只计一人']],
    note: '以上为建议的验收步骤，仍需在现场验证。',
  },
]
const selected = ref(0)
const stage = computed(() => stages[selected.value])

function moveTab(event, index) {
  const last = stages.length - 1
  const target = {
    ArrowRight: (index + 1) % stages.length,
    ArrowLeft: (index + last) % stages.length,
    Home: 0,
    End: last,
  }[event.key]
  if (target === undefined) return
  event.preventDefault()
  selected.value = target
  event.currentTarget.parentElement.querySelectorAll('[role="tab"]')[target].focus()
}
</script>

<template>
  <section id="workflow" class="chapter chapter--workflow" aria-labelledby="chapter-workflow-title">
    <div class="wrap">
      <div class="chapter-heading">
        <p class="chapter-label">咨询流程</p>
        <h2 id="chapter-workflow-title">没网的现场，<br>怎么签到？</h2>
      </div>
      <div class="workflow-layout">
        <div class="workflow-controls">
          <div class="stage-tabs" role="tablist" aria-label="社区活动签到示例的咨询阶段">
            <button v-for="(item, index) in stages" :id="'chapter-tab-' + index" :key="item.name"
                    type="button" role="tab" :aria-selected="selected === index"
                    aria-controls="chapter-stage-panel" :tabindex="selected === index ? 0 : -1"
                    @click="selected = index" @keydown="moveTab($event, index)">{{ item.name }}</button>
          </div>
          <div class="stage-intro">
            <h3>{{ stage.title }}</h3>
            <p>{{ stage.description }}</p>
          </div>
        </div>
        <div id="chapter-stage-panel" class="worksheet-mat" role="tabpanel" tabindex="0" :aria-labelledby="'chapter-tab-' + selected">
          <article class="worksheet">
            <header><span>社区活动签到</span><span>咨询示例</span></header>
            <h3>{{ stage.document }}</h3>
            <table>
              <thead><tr><th v-for="column in stage.columns" :key="column" scope="col">{{ column }}</th></tr></thead>
              <tbody><tr v-for="[field, value] in stage.rows" :key="field"><th scope="row">{{ field }}</th><td>{{ value }}</td></tr></tbody>
            </table>
            <p>{{ stage.note }}</p>
          </article>
        </div>
      </div>
    </div>
  </section>

  <section id="knowledge" class="chapter chapter--knowledge" aria-labelledby="chapter-knowledge-title">
    <div class="wrap knowledge-layout">
      <header>
        <p class="chapter-label">技术参考仓库</p>
        <h2 id="chapter-knowledge-title">技术选型，<br>参考什么？</h2>
        <p class="chapter-body">每个参与咨询的 Agent 都会独立查阅仓库，按当前需求筛选资料，在报告中列出实际引用的来源。</p>
      </header>
      <dl class="source-register">
        <div>
          <dt>GitHub 技术资料</dt>
          <dd>每 12 小时发现新项目并检查已收录的来源。新来源经老板确认，后续按正式版本或提交记录更新。</dd>
        </div>
        <div>
          <dt>已交付的咨询报告</dt>
          <dd>定制报告获批后归档。免费报告交付即归档，经参考价值审核后可被检索。</dd>
        </div>
        <div>
          <dt>匿名案例摘要</dt>
          <dd>其他客户的咨询只可引用已获共享授权、且经老板审核的脱敏摘要。撤回授权后，后续检索随即停止使用。</dd>
        </div>
      </dl>
    </div>
  </section>

  <section id="services" class="chapter chapter--services" aria-labelledby="chapter-services-title">
    <div class="wrap services-layout">
      <header>
        <p class="chapter-label">咨询方式</p>
        <h2 id="chapter-services-title">先看方向，<br>或定制方案。</h2>
        <div class="service-actions">
          <button class="chapter-start" type="button" @click="emit('start')">开始咨询 <span aria-hidden="true">↗</span></button>
          <button class="chapter-help" type="button" @click="emit('support')">联系订单客服 <span aria-hidden="true">→</span></button>
        </div>
      </header>
      <div class="service-list">
        <article class="service-row">
          <h3>免费咨询</h3><strong aria-label="零元"><small>¥</small>0</strong>
          <p>从通用技术路线入手。需求和研究 Agent 给出候选方案与适用条件，生成后直接交付。</p>
          <span class="service-term">每个账号每天可提交 3 次</span>
        </article>
        <article class="service-row">
          <h3>定制咨询</h3><strong aria-label="三元付费咨询"><small>¥</small>3</strong>
          <p>四个 Agent 按你的预算和硬约束编写实施与验证步骤，老板审核通过后开放报告下载。</p>
          <span class="service-term">扫码确认后进入付费咨询工作台</span>
        </article>
      </div>
    </div>
  </section>
</template>

<style scoped>
.chapter {
  --chapter-ink: #301729;
  --chapter-body: #5a4153;
  --chapter-rule: #bba4af;
  padding: clamp(64px, 7vw, 112px) 0;
  margin: 0;
  scroll-margin-top: var(--chapter-nav-h, 56px);
  border: 0;
  border-radius: 0;
  color: var(--chapter-ink);
}
.chapter--workflow { background: #f1e5e9; }
.chapter--services {
  display: grid;
  align-content: center;
  min-height: calc(100svh - var(--header-h) - var(--chapter-nav-h));
  background: #eadbe4;
}
.chapter h2, .chapter h3, .chapter p, .chapter dl, .chapter dd { margin: 0; }
.chapter h2, .chapter h3 { color: inherit; }
.chapter h2 {
  font-size: clamp(40px, 5.3vw, 78px);
  font-weight: 760;
  line-height: 1.08;
  letter-spacing: -.065em;
}
.chapter .chapter-label {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: clamp(20px, 2.3vw, 34px);
  color: var(--chapter-body);
  font-size: .86rem;
  font-weight: 680;
  letter-spacing: .06em;
}
.chapter-label::before { content: ''; width: 25px; height: 2px; background: currentColor; }
.chapter-body, .stage-intro p, .source-register dd, .service-row p {
  font-size: clamp(15px, 1.2vw, 18px);
  line-height: 1.8;
  color: var(--chapter-body);
}
.chapter-heading { margin-bottom: clamp(28px, 3.5vw, 52px); }
.workflow-layout, .knowledge-layout, .services-layout {
  display: grid;
  grid-template-columns: minmax(0, .78fr) minmax(0, 1.22fr);
  gap: clamp(32px, 7vw, 108px);
}
.workflow-controls { padding-top: 10px; }
.stage-tabs { display: flex; border-bottom: 1px solid var(--chapter-rule); }
.stage-tabs button, .chapter-help, .chapter-start {
  appearance: none; position: relative; font-family: inherit; font-size: 1rem; cursor: pointer;
  box-shadow: none; margin: 0; min-width: 0; min-height: 44px;
}
.stage-tabs button {
  flex: 1; border: 0; border-bottom: 3px solid transparent; border-radius: 0; padding: 7px 5px;
  color: var(--chapter-body); background: transparent; font-weight: 570;
}
.stage-tabs button[aria-selected="true"] { border-bottom-color: #763762; color: #582745; font-weight: 740; }
.stage-tabs button:hover { background: #e8d5df; }
.chapter :is(button, [tabindex="0"]):focus-visible { outline: 2px solid #932a72; outline-offset: 3px; }
.stage-intro { padding: clamp(26px, 3.4vw, 50px) 0 16px; }
.stage-intro h3 { font-size: clamp(23px, 2.4vw, 36px); line-height: 1.24; letter-spacing: -.04em; }
.stage-intro p { margin-top: 14px; max-width: 29em; }
.worksheet-mat {
  display: grid; place-items: center; padding: clamp(24px, 3.5vw, 58px);
  background: radial-gradient(ellipse at 82% 100%, #c8a3ba, transparent 66%), #d9bccb;
  overflow: hidden;
}
.worksheet {
  width: min(100%, 480px); box-sizing: border-box; padding: clamp(22px, 2.6vw, 40px);
  background: #fff7f4; color: #35242e; box-shadow: 4px 6px 0 #eedbe1, 9px 12px 0 #b691a8;
  border-radius: 0; border: 1px solid #b89ba8;
}
.worksheet header { display: flex; align-items: center; justify-content: space-between; gap: 12px; border-bottom: 1px solid #bca5af; padding-bottom: 10px; color: #6c4c61; font-size: .76rem; }
.worksheet h3 { margin: 20px 0 14px; font-size: clamp(22px, 2.35vw, 36px); line-height: 1.2; letter-spacing: -.04em; }
.worksheet table { border-collapse: collapse; width: 100%; font-size: .82rem; }
.worksheet :is(th, td) { text-align: left; vertical-align: top; padding: 8px 4px; border-bottom: 1px solid #ddcbd2; color: inherit; }
.worksheet th:first-child { width: 38%; padding-left: 0; }
.worksheet thead th { color: #765e6e; font-size: .72rem; font-weight: 550; border-bottom-color: #a28796; }
.worksheet tbody th { font-weight: 630; }
.worksheet p { margin-top: 14px; font-size: .76rem; line-height: 1.7; color: #6c5062; }
.chapter--knowledge { background: #2c192e; --chapter-ink: #fceef6; --chapter-body: #d6c1d0; --chapter-rule: #73516b; }
.knowledge-layout, .services-layout { align-items: start; }
.chapter .chapter-body { margin-top: 23px; max-width: 30em; }
.source-register, .service-list { border-top: 1px solid var(--chapter-rule); }
.source-register > div { border-bottom: 1px solid var(--chapter-rule); padding: clamp(21px, 2.5vw, 37px) 0; }
.source-register dt { font-size: clamp(22px, 2.25vw, 34px); letter-spacing: -.03em; font-weight: 650; line-height: 1.3; }
.source-register dd { margin-top: 9px; max-width: 35em; }
.service-row {
  display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 8px 20px;
  padding: clamp(18px, 2.4vw, 36px) 0; border-bottom: 1px solid var(--chapter-rule);
}
.service-row h3 { font-size: clamp(24px, 2.4vw, 36px); letter-spacing: -.04em; }
.service-row strong { font-family: var(--font-display, inherit); font-weight: 490; font-size: clamp(44px, 4.5vw, 70px); line-height: 1; letter-spacing: -.065em; }
.service-row small { font-size: .43em; margin-right: .12em; vertical-align: .2em; }
.service-row p, .service-term { grid-column: 1 / -1; }
.service-term { color: #62475a; font-size: .83rem; margin-top: 4px; }
.service-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 12px 20px; margin-top: clamp(24px, 3.5vw, 50px); }
.chapter-start { padding: 11px 18px; border-radius: 100px; border: 1px solid #382132; background: #382132; color: #fff0f7; font-weight: 650; }
.chapter-help { padding: 8px 0; border: 0; background: transparent; color: var(--chapter-ink); }
.chapter-start span, .chapter-help span { margin-left: .45em; }
.chapter-start:hover { background: #582c4a; }
.chapter-help:hover { text-decoration: underline; }
@media (max-width: 760px) {
  .workflow-layout, .knowledge-layout, .services-layout { grid-template-columns: 1fr; gap: 26px; }
  .chapter { padding: 58px 0; }
  .chapter-heading { margin-bottom: 21px; }
  .workflow-controls { padding-top: 0; }
  .stage-intro { padding: 19px 0 0; }
  .stage-intro p { margin-top: 8px; }
  .source-register dd { max-width: none; }
  .service-actions { margin-top: 20px; }
}
@media (max-width: 380px) {
  .worksheet-mat { padding: 18px 16px 24px; }
  .worksheet { padding: 18px; }
}
</style>
