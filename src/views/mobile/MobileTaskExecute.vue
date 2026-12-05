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
    @rescan="onRescan"
    @exception="exceptionOpen = true"
    @unlock="idle.unlock()"
    @confirm="submitConfirm"
  >
    <template #banner>
      <FeedbackBanner ref="bannerRef" :tone="feedback.tone" :text="feedback.text" />
    </template>

    <template #header-fields>
      <template v-if="isAssetTask">
        <div><span>资产</span><b>{{ work.item?.code }} {{ work.item?.name }}</b></div>
        <div><span>动作</span><b>{{ work.asset_action || '—' }}</b></div>
        <div><span>库位</span><b>{{ work.from_location?.code || '—' }} → {{ work.to_location?.code || '—' }}</b></div>
      </template>
      <template v-else-if="isCountTask">
        <div><span>物料</span><b>{{ work.item?.code }} {{ work.item?.name }}</b></div>
        <div><span>库位</span><b>{{ work.from_location?.code || '—' }}</b></div>
        <div><span>批次</span><b>{{ work.batch?.batch_no || '—' }}</b></div>
        <div><span>库存状态</span><b>{{ work.stock_status || '—' }}</b></div>
        <div v-if="!isBlindCount"><span>账面</span><b>{{ fmt(work.qty_planned) }} {{ work.uom_code || '' }}</b></div>
        <div><span>已盘</span><b>{{ fmt(work.qty_confirmed) }}</b></div>
      </template>
      <template v-else-if="isConclusionTask">
        <div><span>设备</span><b>{{ work.doc?.equipment_no || '—' }} {{ work.doc?.equipment_name || '' }}</b></div>
        <div><span>安装位置</span><b>{{ work.location?.code || '—' }}</b></div>
        <div><span>安装时间</span><b>{{ fmt(work.doc?.installed_at) }}</b></div>
      </template>
      <template v-else-if="isCompletionTask">
        <div><span>工单</span><b>{{ work.doc?.work_order_no || '—' }}</b></div>
        <div><span>工序</span><b>{{ work.doc?.operation_name || '—' }}</b></div>
        <div><span>设备位置</span><b>{{ work.location?.code || '—' }}</b></div>
        <div><span>计划工时</span><b>{{ fmt(work.doc?.planned_duration_minutes) }}</b></div>
      </template>
      <template v-else>
        <div><span>物料</span><b>{{ work.item?.code }} {{ work.item?.name }}</b></div>
        <div><span>库位</span><b>{{ work.from_location?.code || '—' }} → {{ work.to_location?.code || '—' }}</b></div>
        <div><span>批次</span><b>{{ work.batch?.batch_no || '—' }}</b></div>
        <div><span>容器</span><b>{{ work.handling_unit?.hu_no || '—' }}</b></div>
        <div><span>计划</span><b>{{ fmt(work.qty_planned) }} {{ work.uom_code || '' }}</b></div>
        <div><span>已确认</span><b>{{ fmt(work.qty_confirmed) }}</b></div>
        <div><span>剩余</span><b>{{ fmt(work.qty_remaining) }}</b></div>
        <div><span>库存状态</span><b>{{ work.stock_status || '—' }}</b></div>
      </template>
    </template>

    <template #notice>
      <p v-if="store.currentTask?.status === 'blocked'" class="exec__blocked">
        任务存在待处理异常，确认已冻结；请回列表「待处理」跟进。
      </p>
      <p v-else-if="store.work && !profileSupported" class="exec__blocked">
        该作业类型暂不支持手持执行{{ store.execution?.mobile_profile === 'none' ? '' : '（模板未注册）' }}，请回桌面端处理。
      </p>
      <p v-else-if="store.work && resultKindUnsupported" class="exec__blocked">
        该任务结果类型未注册，已禁用确认；请回桌面端处理。
      </p>
    </template>

    <template #scan-input>
      <div class="exec__scan">
        <div class="exec__hint">
          <p class="exec__next">{{ nextHint }}</p>
          <button type="button" class="exec__mode" @click="toggleMode">
            {{ mode === 'fast' ? '熟练模式' : '新手模式' }}
          </button>
        </div>
        <ScanInput
          :key="currentStep.key"
          :active="!locked && !!currentStep"
          :profile="rfProfile"
          :hint="`第 ${stepIndex + 1}/${steps.length} 步，扫完自动跳下一步`"
          @scan="onScan"
        />
        <button
          v-if="mode === 'fast' && !isResultOnly"
          type="button"
          class="exec__quick"
          :disabled="store.submitting || !store.capabilities.can_confirm || !profileSupported || resultKindUnsupported"
          @click="quickConfirm"
        >快速确认</button>
      </div>
    </template>

    <template #confirm-form="{ submitting, confirm }">
      <section class="exec__confirm">
        <h3>扫码完成，确认执行</h3>
        <p class="exec__next">{{ nextHint }}</p>
        <template v-if="isConclusionTask">
          <p class="exec__label">验收结论</p>
          <div class="exec__conclusions">
            <button
              v-for="opt in conclusionOptions"
              :key="opt"
              type="button"
              class="exec__conclusion"
              :class="{ 'is-active': form.conclusion === opt }"
              @click="selectConclusion(opt)"
            >{{ opt }}</button>
          </div>
          <label class="exec__label" for="exec-note">
            备注{{ noteRequired ? '（必填）' : '（可选）' }}
          </label>
          <textarea
            id="exec-note"
            v-model="form.note"
            class="exec__note"
            rows="3"
            :placeholder="noteRequired ? '请填写备注' : '可补充说明'"
            @input="persistDraft"
          ></textarea>
        </template>
        <template v-else-if="isCompletionTask">
          <label class="exec__label" for="exec-note">完成备注（可选）</label>
          <textarea
            id="exec-note"
            v-model="form.note"
            class="exec__note"
            rows="3"
            placeholder="可补充服务完成情况"
            @input="persistDraft"
          ></textarea>
        </template>
        <template v-else-if="!resultKindUnsupported">
          <label v-if="!isAssetTask" class="exec__label" for="exec-qty">
            {{ isCountTask ? '实盘数量' : '本次确认数量' }}
          </label>
          <input
            v-if="!isAssetTask"
            id="exec-qty"
            v-model="form.qty"
            class="exec__qty"
            inputmode="decimal"
            :max="qtyMax ?? undefined"
            :placeholder="isCountTask ? '请输入实盘数量' : String(work.qty_remaining ?? '')"
            @input="onQtyInput"
          />
          <p v-if="!isAssetTask" class="exec__unit">单位：{{ work.uom_code || '—' }}</p>
        </template>
        <template v-if="evidencePolicy && !resultKindUnsupported">
          <EvidenceCapture
            v-if="photoPolicy"
            v-model="mediaEvidence"
            kind="photo"
            title="现场照片"
            :min="Number(photoPolicy.min ?? 0)"
            :max="Number(photoPolicy.max ?? 6)"
            :disabled="submitting"
          />
          <EvidenceCapture
            v-if="signaturePolicy"
            v-model="mediaEvidence"
            kind="signature"
            title="客户签名"
            :min="signaturePolicy.required ? 1 : 0"
            :max="1"
            :disabled="submitting"
          />
          <p v-if="!canSubmitEvidence" class="exec__evidence-hint">{{ evidenceHint }}</p>
        </template>
        <button
          type="button"
          class="exec__submit"
          :disabled="submitting || !store.capabilities.can_confirm || !profileSupported || resultKindUnsupported || (isResultOnly && !canSubmitResult) || !canSubmitEvidence"
          @click="confirm"
        >{{ submitting ? '提交中…' : '确认执行' }}</button>
        <button type="button" class="exec__back" @click="restartAll">重新扫码</button>
      </section>
    </template>

    <template #terminal>
      <section v-if="isTerminal" class="exec__terminal">
        <h3>任务状态：{{ STATUS_LABELS[store.currentTask?.status] || store.currentTask?.status }}</h3>
        <p class="exec__next">本单已结束，可继续处理下一单或返回列表。</p>
        <button
          v-if="showNextButton"
          type="button"
          class="exec__next-task"
          :disabled="store.claimingNext"
          @click="goNextTask"
        >{{ store.claimingNext ? '认领中…' : '继续下一单' }}</button>
        <button type="button" class="exec__back" @click="goList">返回列表</button>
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
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMobileTaskStore } from '@/stores/mobileTaskStore'
import { useWorkTaskSocket } from '@/composables/useWorkTaskSocket'
import { useIdleLock } from '@/composables/useIdleLock'
import { useScanStepMachine } from '@/composables/useScanStepMachine'
import { useRfDraft, fingerprint } from '@/composables/useRfDraft'
import { useRfPreferences } from '@/composables/useRfPreferences'
import { useRfTerminalProfile } from '@/composables/useRfTerminalProfile'
import { parseGs1 } from '@/utils/gs1'
import ScanInput from '@/components/mobile/ScanInput.vue'
import FeedbackBanner from '@/components/mobile/FeedbackBanner.vue'
import ExceptionSheet from '@/components/mobile/ExceptionSheet.vue'
import EvidenceCapture from '@/components/mobile/EvidenceCapture.vue'
import WorkExecutionShell from '@/components/work-exec/WorkExecutionShell.vue'
import { errorCopy } from '@/utils/errorCopy'
import { wmsTaskAdapter } from '@/adapters/work/wmsTaskAdapter'
import { resolveProvider } from '@/adapters/work/stepProviders'
import { resolveResultEntry } from '@/adapters/work/resultEntryProviders'
import { track } from '@/services/platform/rfTelemetry'

const STATUS_LABELS = wmsTaskAdapter.statusLabels

const route = useRoute()
const router = useRouter()
const store = useMobileTaskStore()
const idle = useIdleLock({ idleMs: 5 * 60 * 1000 })
const locked = idle.locked

const draft = useRfDraft()
const prefs = useRfPreferences()
const mode = prefs.mode
const { profile: rfProfile } = useRfTerminalProfile({
  capabilities: () => store.capabilities
})

const bannerRef = ref(null)
const feedback = reactive({ tone: 'success', text: '' })

const exceptionOpen = ref(false)
const form = reactive({ qty: '', conclusion: '', note: '' })
let lastScan = null

const work = computed(() => store.work || {})

/** 资产作业：work 载荷带 asset_action（WMS 载荷无此字段）。 */
const isAssetTask = computed(() => !!work.value.asset_action)

/** 盘点：结果录入契约为 counted_qty（不按 task_kind 分支，读后端载荷）。 */
const isCountTask = computed(
  () => work.value.result_entry?.qty_field === 'counted_qty'
)
const isBlindCount = computed(
  () => isCountTask.value && work.value.result_entry?.blind !== false
)

/** 结果录入契约（验收=conclusion / 服务=completion）：零行 + 结果字段。 */
const resultEntry = computed(() => work.value.result_entry || null)
const resultStrategy = computed(() => resolveResultEntry(resultEntry.value?.kind))
const isResultOnly = computed(() => !!resultStrategy.value)
/** 结果区分派 fail-closed（I9）：下发了未注册 kind 即禁用，不回退数量路径。 */
const resultKindUnsupported = computed(
  () => !!resultEntry.value?.kind && !resultStrategy.value
)
const isConclusionTask = computed(() => resultEntry.value?.kind === 'conclusion')
const isCompletionTask = computed(() => resultEntry.value?.kind === 'completion')
const conclusionOptions = computed(() => resultEntry.value?.options || [])
const noteRequired = computed(() => (
  (resultEntry.value?.note_required_for || []).includes(form.conclusion)
))
const canSubmitResult = computed(() => (
  !resultStrategy.value
  || resultStrategy.value.canSubmit({ form, entry: resultEntry.value })
))

/** 证据策略（后端 result_entry.evidence 原样下发；缺失即不采集）。 */
const evidencePolicy = computed(() => resultEntry.value?.evidence || null)
const photoPolicy = computed(() => evidencePolicy.value?.photo || null)
const signaturePolicy = computed(() => evidencePolicy.value?.signature || null)
const mediaEvidence = ref([])
const photoEvidence = computed(() => mediaEvidence.value.filter(item => item.kind === 'photo'))
const signatureEvidence = computed(
  () => mediaEvidence.value.filter(item => item.kind === 'signature')
)
const canSubmitEvidence = computed(() => {
  const policy = evidencePolicy.value
  if (!policy) return true
  if (photoPolicy.value) {
    const count = photoEvidence.value.length
    if (count < Number(photoPolicy.value.min ?? 0)) return false
    if (count > Number(photoPolicy.value.max ?? 6)) return false
  }
  if (signaturePolicy.value?.required && !signatureEvidence.value.length) return false
  return true
})
const evidenceHint = computed(() => {
  const policy = evidencePolicy.value
  if (!policy) return ''
  if (photoPolicy.value) {
    const count = photoEvidence.value.length
    const min = Number(photoPolicy.value.min ?? 0)
    if (count < min) return `请至少拍摄 ${min} 张现场照片`
    if (count > Number(photoPolicy.value.max ?? 6)) {
      return `现场照片最多 ${Number(photoPolicy.value.max ?? 6)} 张`
    }
  }
  if (signaturePolicy.value?.required && !signatureEvidence.value.length) {
    return '请采集客户签名'
  }
  return ''
})

function resetMediaEvidence() {
  mediaEvidence.value = []
}

function selectConclusion(opt) {
  form.conclusion = opt
  if (!noteRequired.value) form.note = ''
  persistDraft()
}

function fmt(value) {
  return value === null || value === undefined ? '—' : value
}

function say(tone, text) {
  feedback.tone = tone
  feedback.text = text
}

const steps = computed(() => wmsTaskAdapter.buildSteps({
  work: work.value,
  scanTargets: store.scanTargets,
  execution: store.execution
}))

/** 未知 / 缺失 mobile_profile 一律 fail-closed：禁止扫码与确认。 */
const profileSupported = computed(
  () => !!resolveProvider(store.execution?.mobile_profile)
)

const {
  stepIndex, evidence, currentStep, stepStatus,
  scan, rescan, restart: restartSteps, restore
} = useScanStepMachine(steps)

const qtyMax = computed(() => {
  const value = Number(work.value.qty_remaining)
  return Number.isFinite(value) && value > 0 ? value : null
})

const nextHint = computed(() => wmsTaskAdapter.nextStepHint({
  currentStep: currentStep.value,
  steps: steps.value,
  evidence,
  resultEntry: resultEntry.value
}))

const canOperate = computed(() => {
  const status = store.currentTask?.status
  return profileSupported.value
    && !resultKindUnsupported.value
    && ['ready', 'claimed', 'in_progress'].includes(status)
})

/** T17：终态区（done/cancelled），blocked 仍走异常提示。 */
const isTerminal = computed(() => ['done', 'cancelled'].includes(store.currentTask?.status))
const showNextButton = computed(() => isTerminal.value && !prefs.autoNext.value)

function taskKey() {
  return store.taskId || route.params.taskId || ''
}

function setQtyDefault() {
  // 结果型任务（验收/服务）没有数量录入
  if (isResultOnly.value) return
  // 盲盘不预填任何数量，避免账面数影响实盘结果
  if (isBlindCount.value) {
    form.qty = ''
    return
  }
  const remaining = work.value.qty_remaining
  if (remaining !== null && remaining !== undefined) {
    form.qty = String(remaining)
    return
  }
  const planned = work.value.qty_planned
  form.qty = planned !== null && planned !== undefined ? String(planned) : ''
}

function persistDraft() {
  const id = taskKey()
  if (!id || !store.work) return
  draft.saveDraft(id, {
    stepIndex: stepIndex.value,
    evidence: { ...evidence },
    qty: form.qty,
    conclusion: form.conclusion,
    note: form.note,
    fp: fingerprint(work.value, steps.value)
  })
}

/** GS1 串按当前步骤取对应字段；未解析到或步骤无对应字段时整串原样。 */
function resolveScanValue(step, raw, parsed) {
  if (!parsed) return raw
  if (step?.key === 'item_code' && parsed.gtin) return parsed.gtin
  if (step?.key === 'batch_no' && parsed.batch) return parsed.batch
  if (step?.key === 'serial_no' && parsed.serial) return parsed.serial
  return raw
}

function onScan(value) {
  const step = currentStep.value
  const normalized = String(value).trim()
  const parsed = parseGs1(normalized)
  const scanned = resolveScanValue(step, normalized, parsed)
  const now = Date.now()
  const indexBefore = stepIndex.value
  // 逐件步骤（序列号）需要连续扫不同值，重复判定交给步骤机。
  if (step && !step.repeat && lastScan && lastScan.stepKey === step.key
    && lastScan.value === normalized && now - lastScan.at < 500) {
    say('warn', '已扫过，请扫描下一步目标')
    return
  }
  const result = scan(scanned)
  if (!result.step) return
  if (!result.ok) {
    if (result.reason === 'duplicate') say('warn', '序列号重复，请扫描其他件')
    else say('error', `${result.step.title}不符：${scanned}`)
    return
  }
  lastScan = { stepKey: result.step.key, value: normalized, at: now }
  if (result.progress && !result.progress.done) {
    say('success', `序列号已扫 ${result.progress.collected}/${result.progress.required}`)
  } else {
    say('success', `${result.step.title}成功`)
  }
  track('rf_step_scan', {
    task_id: taskKey(), step_index: indexBefore, step_key: result.step.key
  })
  if (result.complete && !isResultOnly.value) {
    // GS1 数量优先；无数量字段再回落到剩余量默认值。
    if (parsed?.qty) form.qty = parsed.qty
    else setQtyDefault()
  }
  persistDraft()
}

/** T18：guided/fast 仅本地偏好，不改变服务端校验与幂等。 */
function toggleMode() {
  const fast = mode.value === 'fast'
  prefs.setMode(fast ? 'guided' : 'fast')
  say('success', fast ? '已切换为引导模式' : '已切换为快速模式')
}

function onRescan() {
  lastScan = null
  rescan()
  persistDraft()
}

function restartAll() {
  lastScan = null
  draft.clearDraft(taskKey())
  form.qty = ''
  form.conclusion = ''
  form.note = ''
  resetMediaEvidence()
  restartSteps()
}

function onQtyInput() {
  const max = qtyMax.value
  if (max !== null) {
    const value = Number(form.qty)
    if (Number.isFinite(value) && value > max) {
      form.qty = String(max)
      say('warn', '已满足计划数量，数量已截止')
    }
  }
  persistDraft()
}

/** 短拣：剩余不足时随确认上报异常，由服务端转人工复核。 */
function shortPickException(qty) {
  const remaining = Number(work.value.qty_remaining)
  if (!Number.isFinite(remaining) || remaining <= 0 || qty >= remaining) return null
  const allowed = store.allowedExceptionTypes || []
  if (!allowed.includes('short_pick')) return null
  return { type: 'short_pick', resolution: 'manual_review' }
}

async function quickConfirm() {
  if (!form.qty) setQtyDefault()
  await submitConfirm()
}

function goList() {
  router.replace('/m')
}

/** T17：继续下一单——取候选池首条可抢任务，走 claim 后再进执行页。 */
async function goNextTask() {
  if (store.claimingNext) return
  const res = await store.claimNextTask()
  if (res.busy) return
  if (res.empty) {
    say('warn', '暂无待作业任务')
    return
  }
  if (!res.ok) {
    say('error', errorCopy(res.error?.code, res.error?.message || '认领失败'))
    return
  }
  router.replace(`/m/task/${encodeURIComponent(res.id)}`)
}

/** 终态收尾：仅自动模式且当前视图为候选池时自动进入下一条。 */
async function handleTerminal() {
  if (prefs.autoNext.value && store.scope === 'pool') await goNextTask()
}

async function submitConfirm() {
  if (!profileSupported.value) {
    say('error', '该作业类型暂不支持手持执行')
    return
  }
  if (resultKindUnsupported.value) {
    say('error', '该任务结果类型未注册，请回桌面端处理')
    return
  }
  let qty = 0
  if (isResultOnly.value) {
    if (!canSubmitResult.value) {
      say('error', isConclusionTask.value
        ? (form.conclusion ? '该结论必须填写备注' : '请选择验收结论')
        : '请完善结果后提交')
      return
    }
  } else {
    const rawQty = String(form.qty ?? '').trim()
    qty = Number(rawQty)
    if (isCountTask.value) {
      // 实盘可以为 0，但必须显式录入
      if (rawQty === '' || !Number.isFinite(qty) || qty < 0) {
        say('error', '请输入实盘数量')
        return
      }
    } else if (!isAssetTask.value && (!Number.isFinite(qty) || qty <= 0)) {
      say('error', '确认数量必须大于 0')
      return
    }
  }
  if (!canSubmitEvidence.value) {
    say('error', evidenceHint.value || '请完善现场证据')
    return
  }
  const id = taskKey()
  const exception = (isAssetTask.value || isCountTask.value || isResultOnly.value)
    ? null : shortPickException(qty)
  const payload = wmsTaskAdapter.buildConfirmPayload({
    evidence,
    form,
    clientToken: store.getOrCreateClientToken(),
    exception,
    assetAction: isAssetTask.value ? work.value.asset_action : '',
    resultEntry: resultEntry.value,
    result: resultStrategy.value ? resultStrategy.value.resultOf({ form }) : null,
    resultEvidence: mediaEvidence.value
  })
  const result = await store.submitConfirm(payload)
  if (!result.ok) {
    say('error', errorCopy(result.error.code, result.error.message))
    if (result.error.code === 'TASK_STATUS_INVALID') store.refreshTask()
    if (result.error.code === 'TASK_EXCEPTION_OPEN') {
      store.setScope('exceptions')
      setTimeout(goList, 1200)
    }
    return
  }
  if (result.queued) {
    // 离线入队：服务端未变，不刷新任务、不清 client_token，联网后按原 payload 重放
    draft.clearDraft(id)
    say('warn', '当前离线，已保存到重放队列；联网后自动提交')
    lastScan = null
    restartSteps()
    form.qty = ''
    form.conclusion = ''
    form.note = ''
    resetMediaEvidence()
    return
  }
  draft.clearDraft(id)
  const status = result.data.task_status
  const label = STATUS_LABELS[status] || status
  const doneText = isConclusionTask.value
    ? `已提交验收结论：${form.conclusion}，任务状态：${label}`
    : (isCompletionTask.value
      ? `已提交服务记录，任务状态：${label}`
      : (isAssetTask.value
        ? `已确认，任务状态：${label}`
        : (isCountTask.value
          ? `已盘点 ${qty}，任务状态：${label}`
          : `已确认 ${qty}，任务状态：${label}`)))
  say('success', doneText)
  const err = await store.refreshTask()
  if (!err) {
    lastScan = null
    restartSteps()
    form.qty = ''
    form.conclusion = ''
    form.note = ''
    resetMediaEvidence()
    if (exception) store.setScope('exceptions')
    if (!['ready', 'claimed', 'in_progress'].includes(store.currentTask?.status)) {
      await handleTerminal()
    }
  }
}

async function submitException(payload) {
  const result = await store.submitException(payload)
  if (!result.ok) {
    say('error', errorCopy(result.error.code, result.error.message))
    return
  }
  exceptionOpen.value = false
  say('warn', '异常已上报，任务转待人工处理')
  await store.refreshTask()
  setTimeout(goList, 900)
}

/** 草稿恢复：指纹一致才回填，否则丢弃并提示。 */
function applyDraft(taskId) {
  const saved = draft.loadDraft(taskId)
  if (!saved) return
  if (String(saved.fp) !== String(fingerprint(work.value, steps.value))) {
    draft.clearDraft(taskId)
    say('warn', '任务已变更，已重新开始')
    return
  }
  if (!restore({ stepIndex: saved.stepIndex, evidence: saved.evidence })) {
    draft.clearDraft(taskId)
    return
  }
  if (!isConclusionTask.value) {
    if (saved.qty !== '' && saved.qty !== undefined && saved.qty !== null) {
      form.qty = String(saved.qty)
    } else if (!currentStep.value) {
      setQtyDefault()
    }
  } else {
    form.conclusion = saved.conclusion || ''
    form.note = saved.note || ''
  }
}

async function load() {
  const id = route.params.taskId
  if (!id) return
  draft.flush()
  lastScan = null
  restartSteps()
  form.qty = ''
  form.conclusion = ''
  form.note = ''
  resetMediaEvidence()
  const err = await store.openTask(id)
  if (err) {
    say('error', err.message)
    return
  }
  applyDraft(String(id))
}

function onVisibilityChange() {
  if (document.hidden) draft.flush()
}

function onPageHide() {
  draft.flush()
}

onMounted(() => {
  document.addEventListener('visibilitychange', onVisibilityChange)
  window.addEventListener('pagehide', onPageHide)
})

onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', onVisibilityChange)
  window.removeEventListener('pagehide', onPageHide)
  draft.flush()
})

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
  padding-bottom: calc(16px + env(safe-area-inset-bottom, 0px));
  box-shadow: 0 1px 6px rgba(0, 0, 0, 0.08);
}

.exec__scan { display: flex; flex-direction: column; gap: 10px; }

.exec__hint { display: flex; align-items: center; justify-content: space-between; gap: 10px; }

.exec__next {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: #606266;
}

.exec__mode {
  min-height: 44px;
  padding: 0 12px;
  border: 1px solid #dcdfe6;
  border-radius: 8px;
  background: #fff;
  color: #606266;
  font-size: 13px;
}

.exec__quick {
  width: 100%;
  min-height: 52px;
  border: 1px solid #409eff;
  border-radius: 10px;
  background: #ecf5ff;
  color: #2b6cb0;
  font-size: 16px;
}

.exec__quick:disabled { opacity: 0.6; }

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

.exec__conclusions { display: flex; gap: 10px; margin-bottom: 14px; }

.exec__conclusion {
  flex: 1;
  min-height: 52px;
  border: 2px solid #dcdfe6;
  border-radius: 8px;
  background: #fff;
  font-size: 16px;
  color: #606266;
}

.exec__conclusion.is-active {
  border-color: #409eff;
  background: #ecf5ff;
  color: #409eff;
  font-weight: 600;
}

.exec__note {
  width: 100%;
  box-sizing: border-box;
  padding: 10px 12px;
  margin-bottom: 14px;
  font-size: 15px;
  border: 2px solid #dcdfe6;
  border-radius: 8px;
  resize: vertical;
}

.exec__evidence-hint {
  margin: 10px 0 0;
  color: #e6a23c;
  font-size: 13px;
}

.exec__submit {
  width: 100%;
  min-height: max(56px, var(--rf-confirm-height, 20vh));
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

.exec__terminal {
  background: #fff;
  border-radius: 12px;
  padding: 16px;
  padding-bottom: calc(16px + env(safe-area-inset-bottom, 0px));
  box-shadow: 0 1px 6px rgba(0, 0, 0, 0.08);
}

.exec__terminal h3 { margin: 0 0 8px; font-size: 17px; }

.exec__next-task {
  width: 100%;
  min-height: 56px;
  margin-top: 12px;
  border: none;
  border-radius: 10px;
  background: #409eff;
  color: #fff;
  font-size: 18px;
}

.exec__next-task:disabled { opacity: 0.6; }
</style>
