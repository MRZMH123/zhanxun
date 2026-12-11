<script setup>
import { onMounted, ref } from 'vue'
const collectionQr = import.meta.env.VITE_COLLECTION_QR_URL || ''

const props = defineProps({
  checkout: { type: Object, required: true },
  busy: Boolean,
  error: String
})
const emit = defineEmits(['method', 'confirm', 'back'])
const dialog = ref(null)
const codeOpen = ref(false)
const methods = { wechat: '微信支付', alipay: '支付宝支付' }

function showCode() {
  dialog.value.showModal()
  codeOpen.value = true
}
function openCode(method) {
  emit('method', method)
  showCode()
}
function onClose() {
  codeOpen.value = false
  if (!props.checkout.submitted) emit('method', '')
}
onMounted(() => {
  if (props.checkout.method && props.checkout.payment_flow === 'qr_acknowledged') {
    showCode()
  }
})
</script>

<template>
  <section class="checkout" aria-labelledby="checkout-title">
    <h1 id="checkout-title">付费咨询结算</h1>
    <p class="checkout-goal">{{ checkout.order.goal }}</p>
    <div class="checkout-total"><span>单次付费咨询</span><strong>¥3.00</strong></div>
    <div class="checkout-options">
      <fieldset :disabled="busy || checkout.submitted">
        <legend>选择支付方式</legend>
        <button v-for="(label, method) in methods" :key="method" type="button" class="secondary"
                aria-haspopup="dialog" @click="openCode(method)">{{ label }}</button>
      </fieldset>
      <template v-if="checkout.submitted">
        <p role="status">上次提交的结果尚待确认，可重试同一笔订单。</p>
        <button type="button" :disabled="busy" @click="emit('confirm')">{{ busy ? '正在确认订单…' : '重试确认' }}</button>
      </template>
      <p v-if="error && !codeOpen" class="error" role="alert">{{ error }}</p>
      <button type="button" class="secondary" :disabled="busy || checkout.submitted" @click="emit('back')">返回修改需求</button>
    </div>

    <dialog ref="dialog" class="scan-dialog" aria-labelledby="scan-title" aria-describedby="scan-instructions"
            @close="onClose" @cancel="busy && $event.preventDefault()">
      <div class="scan-heading">
        <h2 id="scan-title">{{ methods[checkout.method] }} · ¥3.00</h2>
        <button type="button" class="ghost" aria-label="关闭" :disabled="busy" autofocus @click="dialog.close()">关闭</button>
      </div>
      <p v-if="collectionQr" id="scan-instructions">请使用微信扫描下方收款码。返回此页点击「我已扫码」即可进入付费咨询，实际到账由商家核对。</p>
      <p v-else id="scan-instructions">当前为结算演示，点击下方按钮可体验付费咨询流程，无需付款。</p>
      <a v-if="collectionQr" :href="collectionQr" target="_blank" rel="noopener" class="qr-image" data-no-ripple aria-label="查看收款码原图（新窗口）">
        <img :src="collectionQr" width="1118" height="1524" alt="商家提供的微信收款二维码">
      </a>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <button type="button" class="acknowledge" :disabled="busy" @click="emit('confirm')">
        {{ busy ? '正在确认订单…' : checkout.submitted ? '重试确认' : collectionQr ? '我已扫码' : '确认演示订单' }}
      </button>
    </dialog>
  </section>
</template>

<style scoped>
.checkout-options { display: grid; gap: 14px; margin-top: 22px; }
.checkout-options fieldset button, .acknowledge { min-height: 46px; }
.scan-dialog {
  width: min(410px, calc(100% - 24px));
  max-height: calc(100dvh - 24px);
  margin: auto;
  padding: clamp(16px, 3vw, 25px);
  border: 1px solid var(--work-edge);
  border-radius: var(--work-radius);
  background: var(--work-panel);
  color: var(--work-type);
  overscroll-behavior: contain;
}
.scan-dialog::backdrop { background: rgb(22 11 25 / .84); }
.scan-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.scan-dialog .scan-heading h2 { margin: 0; }
.scan-dialog .scan-heading button { flex: 0 0 auto; width: auto; min-height: 44px; padding-inline: 12px; }
.scan-dialog #scan-instructions { margin: 7px 0 14px; }
.qr-image { display: block; width: fit-content; margin: auto; }
.qr-image img { display: block; max-width: 100%; width: auto; height: min(50dvh, 425px); object-fit: contain; }
.acknowledge { width: 100%; margin-top: 16px; }
.scan-dialog .error, .checkout-options .error { color: var(--work-danger); }
</style>
