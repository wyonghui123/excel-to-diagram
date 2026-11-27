<template>
  <WorkExecutionShell
    :task-id="store.taskId"
    :task="store.currentTask"
    :work="store.work"
    :capabilities="store.capabilities"
    :status-labels="STATUS_LABELS"
    :step="currentStep"
    :step-index="stepIndex"
    :step-count="steps.length"
    :step-status="stepStatus"
    :evidence="evidence"
    :operable="canOperate"
    :locked="locked"
    :submitting="store.submitting"
    :error="store.error"
    @back="goList"
    @rescan="rescan"
    @exception="exceptionOpen = true"
    @unlock="idle.unlock()"
    @confirm="submitConfirm"
  >
    <template #banner>
      <FeedbackBanner ref="bannerRef" :tone="feedback.tone" :text="feedback.text" />
    </template>

    <template #header-fields>
      <div><span>物料</span><b>{{ work.item?.code }} {{ work.item?.name }}</b></div>
      <div><span>库位</span><b>{{ work.from_location?.code || '—' }} → {{ work.to_location?.code || '—' }}</b></div>
      <div><span>批次</span><b>{{ work.batch?.batch_no || '—' }}</b></div>
      <div><span>容器</span><b>{{ work.handling_unit?.hu_no || '—' }}</b></div>
      <div><span>计划</span><b>{{ fmt(work.qty_planned) }} {{ work.uom_code || '' }}</b></div>
      <div><span>已确认</span><b>{{ fmt(work.qty_confirmed) }}</b></div>
      <div><span>剩余</span><b>{{ fmt(work.qty_remaining) }}</b></div>
      <div><span>库存状态</span><b>{{ work.stock_status || '—' }}</b></div>
    </template>

    <template #notice>
      <p v-if="store.currentTask?.status === 'blocked'" class="exec__blocked">
        任务存在待处理异常，确认已冻结；请回列表「待处理」跟进。
      </p>
    </template>

    <template #scan-input>
      <ScanInput
        :key="currentStep.key"
        :active="!locked && !!currentStep"
        :hint="`第 ${stepIndex + 1}/${steps.length} 步，扫完自动跳下一步`"
        @scan="onScan"
      />
    </template>

    <template #confirm-form="{ submitting, confirm }">
      <section class="exec__confirm">
        <h3>扫码完成，确认执行</h3>
        <label class="exec__label" for="exec-qty">本次确认数量</label>
        <input
          id="exec-qty"
          v-model="form.qty"
          class="exec__qty"
          inputmode="decimal"
          :placeholder="String(work.qty_remaining ?? '')"
        />
        <p class="exec__unit">单位：{{ work.uom_code || '—' }}</p>
        <button
          type="button"
          class="exec__submit"
          :disabled="submitting || !store.capabilities.can_confirm"
          @click="confirm"
        >{{ submitting ? '提交中…' : '确认执行' }}</button>
        <button type="button" class="exec__back" @click="restartSteps">重新扫码</button>
      </section>
    </template>

    <template #exception-form>
      <ExceptionSheet
        v-if="exceptionOpen"
        :allowed-types="store.allowedExceptionTypes"
        :submitting="store.submitting"
        @close="exceptionOpen = false"
        @submit="submitException"
      />
    </template>
  </WorkExecutionShell>
</template>

<script setup>
/**
 * MobileTaskExecute - 作业执行页（WMS 组装层）。
 *
 * 页面骨架交给 WorkExecutionShell，WMS 字段映射与载荷形状来自 wmsTaskAdapter；
 * 本地扫码只做「提前报错」，最终合法性以服务端 scan_evidence 校验为准。
 * 任务状态刷新走 socket 触发 + 15s 轮询兜底，均复用页面重拉。
 */
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMobileTaskStore } from '@/stores/mobileTaskStore'
import { useWorkTaskSocket } from '@/composables/useWorkTaskSocket'
import { useIdleLock } from '@/composables/useIdleLock'
import { useScanStepMachine } from '@/composables/useScanStepMachine'
import ScanInput from '@/components/mobile/ScanInput.vue'
import FeedbackBanner from '@/components/mobile/FeedbackBanner.vue'
import ExceptionSheet from '@/components/mobile/ExceptionSheet.vue'
import WorkExecutionShell from '@/components/work-exec/WorkExecutionShell.vue'
import { wmsTaskAdapter } from '@/adapters/work/wmsTaskAdapter'

const STATUS_LABELS = wmsTaskAdapter.statusLabels

const route = useRoute()
const router = useRouter()
const store = useMobileTaskStore()
const idle = useIdleLock({ idleMs: 5 * 60 * 1000 })
const locked = idle.locked

const bannerRef = ref(null)
const feedback = reactive({ tone: 'success', text: '' })

const exceptionOpen = ref(false)
const form = reactive({ qty: '' })

const work = computed(() => store.work || {})

function fmt(value) {
  return value === null || value === undefined ? '—' : value
}

function say(tone, text) {
  feedback.tone = tone
  feedback.text = text
}

const steps = computed(() => wmsTaskAdapter.buildSteps({
  work: work.value,
  scanTargets: store.scanTargets
}))

const {
  stepIndex, evidence, currentStep, stepStatus,
  scan, rescan, restart: restartSteps
} = useScanStepMachine(steps)

const canOperate = computed(() => {
  const status = store.currentTask?.status
  return ['ready', 'claimed', 'in_progress'].includes(status)
})

function onScan(value) {
  const result = scan(value)
  if (!result.step) return
  if (!result.ok) {
    say('error', `${result.step.title}不符：${value}`)
    return
  }
  say('success', `${result.step.title}成功`)
  if (result.complete) {
    form.qty = work.value.qty_remaining !== null && work.value.qty_remaining !== undefined
      ? String(work.value.qty_remaining)
      : (work.value.qty_planned !== null ? String(work.value.qty_planned) : '')
  }
}

function goList() {
  router.replace('/m')
}

async function submitConfirm() {
  const qty = Number(form.qty)
  if (!Number.isFinite(qty) || qty <= 0) {
    say('error', '确认数量必须大于 0')
    return
  }
  const payload = wmsTaskAdapter.buildConfirmPayload({
    evidence,
    form,
    clientToken: store.getOrCreateClientToken()
  })
  const result = await store.submitConfirm(payload)
  if (!result.ok) {
    say('error', result.error.message)
    if (result.error.code === 'TASK_STATUS_INVALID') store.refreshTask()
    return
  }
  const status = result.data.task_status
  say('success', `已确认 ${qty}，任务状态：${STATUS_LABELS[status] || status}`)
  const err = await store.refreshTask()
  if (!err) {
    restartSteps()
    form.qty = ''
    if (!['ready', 'claimed', 'in_progress'].includes(store.currentTask?.status)) {
      setTimeout(goList, 800)
    }
  }
}

async function submitException(payload) {
  const result = await store.submitException(payload)
  if (!result.ok) {
    say('error', result.error.message)
    return
  }
  exceptionOpen.value = false
  say('warn', '异常已上报，任务转待人工处理')
  await store.refreshTask()
  setTimeout(goList, 900)
}

async function load() {
  const id = route.params.taskId
  if (!id) return
  stepIndex.value = 0
  form.qty = ''
  const err = await store.openTask(id)
  if (err) say('error', err.message)
}

// socket / 轮询触发刷新：仅在任务状态变化时提示，不打断已扫步骤
useWorkTaskSocket(
  () => store.taskId,
  async () => {
    const before = store.currentTask?.status
    const err = await store.refreshTask()
    if (err) return
    const after = store.currentTask?.status
    if (after && after !== before) {
      say(after === 'blocked' ? 'error' : 'success',
        `任务状态已更新：${STATUS_LABELS[after] || after}`)
    }
  }
)

watch(() => route.params.taskId, (val, old) => {
  if (val && val !== old) load()
}, { immediate: true })
</script>

<style scoped>
.exec__blocked {
  margin: 0;
  padding: 12px;
  border-radius: 10px;
  background: #fef0f0;
  color: #b93a3a;
  font-size: 14px;
}

.exec__confirm {
  background: #fff;
  border-radius: 12px;
  padding: 16px;
  box-shadow: 0 1px 6px rgba(0, 0, 0, 0.08);
}

.exec__confirm h3 { margin: 0 0 12px; font-size: 17px; }

.exec__label { display: block; font-size: 14px; color: #606266; margin-bottom: 6px; }

.exec__qty {
  width: 100%;
  box-sizing: border-box;
  min-height: 56px;
  padding: 0 14px;
  font-size: 20px;
  border: 2px solid #dcdfe6;
  border-radius: 8px;
}

.exec__unit { margin: 6px 0 14px; font-size: 13px; color: #909399; }

.exec__submit {
  width: 100%;
  min-height: 56px;
  border: none;
  border-radius: 10px;
  background: #409eff;
  color: #fff;
  font-size: 18px;
}

.exec__submit:disabled { opacity: 0.6; }

.exec__back {
  width: 100%;
  min-height: 48px;
  margin-top: 10px;
  border: 1px solid #dcdfe6;
  border-radius: 10px;
  background: #fff;
  font-size: 15px;
}
</style>
