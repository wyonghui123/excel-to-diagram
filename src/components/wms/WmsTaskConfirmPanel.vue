<template>
  <div class="wms-panel" data-test="wms-confirm-panel">
    <h4 class="wms-title">
      作业执行
      <span class="wms-kind">{{ task.task_kind }}</span>
    </h4>

    <div v-if="terminal" class="wms-hint" data-test="wms-terminal">
      任务已结束（{{ task.status }}），无可执行操作。
    </div>

    <div v-else-if="isProduction" class="wms-hint" data-test="wms-production-hint">
      生产工序报工请在生产报工页面执行（三量与工艺参数采集）。
    </div>

    <template v-else>
      <div v-if="isMove" class="wms-row">
        <label class="wms-label">确认数量</label>
        <input
          v-model.number="qty"
          type="number"
          min="0"
          step="any"
          class="wms-input"
          data-test="wms-qty"
        >
      </div>

      <div v-if="isMeasurement" class="wms-block" data-test="wms-measurements">
        <label class="wms-label">采集读数</label>
        <div v-for="(row, idx) in measurements" :key="idx" class="wms-line">
          <input v-model.number="row.item_id" class="wms-input wms-sm" placeholder="物料ID">
          <input v-model.number="row.characteristic_id" class="wms-input wms-sm" placeholder="特性ID">
          <input v-model.number="row.value_num" class="wms-input wms-sm" placeholder="数值">
        </div>
        <button type="button" class="wms-link" @click="addMeasurement">+ 增加读数</button>
      </div>

      <div v-if="isService" class="wms-block" data-test="wms-spares">
        <label class="wms-label">备件出库行</label>
        <div v-for="(row, idx) in spareLines" :key="idx" class="wms-line">
          <input v-model.number="row.item_id" class="wms-input wms-sm" placeholder="物料ID">
          <input v-model.number="row.qty" class="wms-input wms-sm" placeholder="数量">
          <input v-model.number="row.location_id" class="wms-input wms-sm" placeholder="库位ID">
        </div>
        <button type="button" class="wms-link" @click="addSpare">+ 增加备件行</button>
      </div>

      <div class="wms-block" data-test="wms-exception">
        <label class="wms-label">异常（可选，组合由服务端校验）</label>
        <div class="wms-line">
          <select v-model="exceptionType" class="wms-input wms-sm">
            <option value="">无异常</option>
            <option v-for="type in exceptionTypes" :key="type" :value="type">{{ type }}</option>
          </select>
          <select v-model="resolution" :disabled="!exceptionType" class="wms-input wms-sm">
            <option value="">处置方式</option>
            <option v-for="item in availableResolutions" :key="item" :value="item">{{ item }}</option>
          </select>
        </div>
      </div>

      <div class="wms-actions">
        <button type="button" class="wms-btn" :disabled="busy" @click="submit">
          {{ busy ? '提交中…' : '确认作业' }}
        </button>
        <span v-if="message" class="wms-msg" :class="{ 'wms-error': failed }">{{ message }}</span>
      </div>
    </template>

    <div class="wms-block" data-test="wms-escalate">
      <label class="wms-label">升级已有异常为案</label>
      <div class="wms-line">
        <input v-model.number="exceptionId" class="wms-input wms-sm" placeholder="异常ID">
        <button type="button" class="wms-link" :disabled="escalating" @click="escalate">
          {{ escalating ? '升级中…' : '升级' }}
        </button>
      </div>
      <span v-if="escalateMessage" class="wms-msg" :class="{ 'wms-error': escalateFailed }">
        {{ escalateMessage }}
      </span>
    </div>

    <div v-if="isMeasurement" class="wms-block" data-test="wms-reverse">
      <label class="wms-label">冲销读数（反向行是权威）</label>
      <div class="wms-line">
        <input v-model.number="reverseRecordId" class="wms-input wms-sm" placeholder="读数ID">
        <input v-model="reverseReason" class="wms-input" placeholder="冲销原因">
        <button type="button" class="wms-link" :disabled="reversing" @click="reverse">
          {{ reversing ? '冲销中…' : '冲销' }}
        </button>
      </div>
      <span v-if="reverseMessage" class="wms-msg" :class="{ 'wms-error': reverseFailed }">
        {{ reverseMessage }}
      </span>
    </div>
  </div>
</template>

<script setup>
import { ref, computed } from 'vue'
import { confirmTask, escalateException, reverseMeasurement } from '@/services/domain/X1/taskBoardService'
import { isMoveKind } from '@/constants/taskKind'

const props = defineProps({
  task: { type: Object, required: true }
})
const emit = defineEmits(['confirmed'])

const TERMINAL = ['done', 'failed', 'cancelled', 'skipped', 'dead']

/** 异常矩阵仅作下拉提示；组合合法性以服务端 EXCEPTION_MATRIX 为准。 */
const EXCEPTION_MATRIX = {
  short_pick: ['reallocate', 'adjust', 'reserve_release', 'manual_review', 'escalate_case'],
  damage: ['adjust', 'reserve_release', 'manual_review', 'escalate_case'],
  wrong_item: ['reserve_release', 'return_to_stock', 'manual_review', 'escalate_case'],
  empty_location: ['reallocate', 'reserve_release', 'manual_review', 'escalate_case'],
  qty_mismatch: ['reallocate', 'adjust', 'reserve_release', 'return_to_stock', 'manual_review', 'escalate_case'],
  hu_mismatch: ['return_to_stock', 'manual_review', 'escalate_case'],
  other: ['manual_review', 'escalate_case']
}
const exceptionTypes = Object.keys(EXCEPTION_MATRIX)

const taskId = computed(() => String(props.task?.id || props.task?.task_id || ''))
const terminal = computed(() => TERMINAL.includes(props.task?.status))
const isProduction = computed(() => props.task?.task_kind === 'production_operation')
const isMove = computed(() => isMoveKind(props.task?.task_kind))
const isMeasurement = computed(() => (
  ['inspection_line', 'inspection'].includes(props.task?.doc_ref_type)
))
const isService = computed(() => (
  props.task?.doc_ref_type === 'work_order_operation'
  && !isProduction.value
  && !isMeasurement.value
))

const qty = ref(null)
const measurements = ref([{ item_id: null, characteristic_id: null, value_num: null }])
const spareLines = ref([{ item_id: null, qty: null, location_id: null }])
const exceptionType = ref('')
const resolution = ref('')
const availableResolutions = computed(() => EXCEPTION_MATRIX[exceptionType.value] || [])

const busy = ref(false)
const message = ref('')
const failed = ref(false)

const exceptionId = ref(null)
const escalating = ref(false)
const escalateMessage = ref('')
const escalateFailed = ref(false)

const reverseRecordId = ref(null)
const reverseReason = ref('')
const reversing = ref(false)
const reverseMessage = ref('')
const reverseFailed = ref(false)

function addMeasurement() {
  measurements.value.push({ item_id: null, characteristic_id: null, value_num: null })
}

function addSpare() {
  spareLines.value.push({ item_id: null, qty: null, location_id: null })
}

/** 幂等 token：同一任务的重试复用原 token，成功后清除。 */
function tokenKey() {
  return `wms-confirm-token:${taskId.value}`
}

function ensureToken() {
  const existing = sessionStorage.getItem(tokenKey())
  if (existing) return existing
  const webCrypto = typeof window !== 'undefined' ? window.crypto : null
  const token = (webCrypto && webCrypto.randomUUID)
    ? webCrypto.randomUUID()
    : `wms-${Date.now()}-${Math.random().toString(16).slice(2)}`
  sessionStorage.setItem(tokenKey(), token)
  return token
}

function clearToken() {
  sessionStorage.removeItem(tokenKey())
}

function buildLines() {
  if (isMove.value) {
    return [{ seq: 1, qty: Number(qty.value) || 0 }]
  }
  if (isMeasurement.value) {
    return [{ seq: 1, qty: 1 }]
  }
  return spareLines.value
    .filter(row => row.item_id && Number(row.qty) > 0)
    .map((row, index) => ({
      seq: index + 1,
      item_id: row.item_id,
      qty: Number(row.qty),
      location_id: row.location_id
    }))
}

function buildMeasurements() {
  if (!isMeasurement.value) return undefined
  return measurements.value
    .filter(row => row.item_id && row.characteristic_id && row.value_num !== null && row.value_num !== '')
    .map(row => ({
      item_id: row.item_id,
      characteristic_id: row.characteristic_id,
      value_num: Number(row.value_num)
    }))
}

function buildPayload() {
  const payload = { client_token: ensureToken(), lines: buildLines() }
  const rows = buildMeasurements()
  if (rows && rows.length) payload.measurements = rows
  if (exceptionType.value && resolution.value) {
    payload.exception = { type: exceptionType.value, resolution: resolution.value }
  }
  return payload
}

async function submit() {
  busy.value = true
  message.value = ''
  failed.value = false
  try {
    const res = await confirmTask(taskId.value, buildPayload())
    if (!res || res.success !== true) {
      throw new Error(res?.message || '确认失败')
    }
    clearToken()
    message.value = res.data?.idempotent_replay ? '已确认（幂等重放）' : '确认成功'
    emit('confirmed', res.data)
  } catch (e) {
    failed.value = true
    message.value = e?.response?.data?.message || e?.message || String(e)
  } finally {
    busy.value = false
  }
}

async function escalate() {
  if (!exceptionId.value) return
  escalating.value = true
  escalateMessage.value = ''
  escalateFailed.value = false
  try {
    const res = await escalateException(taskId.value, exceptionId.value, {})
    if (!res || res.success !== true) {
      throw new Error(res?.message || '升级失败')
    }
    escalateMessage.value = `已升级为案 #${res.data?.case_id ?? ''}`
  } catch (e) {
    escalateFailed.value = true
    escalateMessage.value = e?.response?.data?.message || e?.message || String(e)
  } finally {
    escalating.value = false
  }
}

async function reverse() {
  if (!reverseRecordId.value) return
  reversing.value = true
  reverseMessage.value = ''
  reverseFailed.value = false
  try {
    const res = await reverseMeasurement(
      taskId.value, reverseRecordId.value, { reason: reverseReason.value || undefined })
    if (!res || res.success !== true) {
      throw new Error(res?.message || '冲销失败')
    }
    reverseMessage.value = `已冲销（反向行 #${res.data?.reversal_id ?? ''}）`
    emit('confirmed', res.data)
  } catch (e) {
    reverseFailed.value = true
    reverseMessage.value = e?.response?.data?.message || e?.message || String(e)
  } finally {
    reversing.value = false
  }
}
</script>

<style scoped>
.wms-panel {
  margin: 12px 0;
  padding: 12px;
  border: 1px solid var(--color-border);
  border-radius: 8px;
  background: var(--color-bg-container, #fff);
}
.wms-title { margin: 0 0 8px; font-size: 14px; }
.wms-kind { margin-left: 6px; color: var(--color-text-secondary); font-weight: normal; }
.wms-hint { color: var(--color-text-secondary); font-size: 13px; padding: 4px 0; }
.wms-row, .wms-line { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.wms-block { margin-bottom: 10px; }
.wms-label { display: block; font-size: 12px; color: var(--color-text-secondary); margin-bottom: 4px; }
.wms-input { padding: 4px 8px; border: 1px solid var(--color-border); border-radius: 4px; }
.wms-sm { width: 120px; }
.wms-link { border: none; background: none; color: var(--color-primary); cursor: pointer; font-size: 12px; }
.wms-btn { padding: 6px 14px; border: none; border-radius: 4px; background: var(--color-primary); color: #fff; cursor: pointer; }
.wms-btn:disabled { opacity: .6; cursor: not-allowed; }
.wms-actions { display: flex; align-items: center; gap: 10px; margin: 10px 0; }
.wms-msg { font-size: 12px; color: var(--color-text-secondary); }
.wms-error { color: #f56c6c; }
</style>
