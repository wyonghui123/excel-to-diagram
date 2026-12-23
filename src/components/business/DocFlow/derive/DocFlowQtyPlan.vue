<template>
  <div class="doc-flow-qty-plan" data-test="qty-plan" :data-mode="mode">
    <div v-if="entries.length" class="doc-flow-qty-plan__rows">
      <div class="doc-flow-qty-plan__rows-title">本次派生数量</div>
      <div
        v-for="entry in entries"
        :key="entry.key"
        class="doc-flow-qty-plan__row"
        data-test="qty-row"
        :data-source-id="entry.source_id"
        :class="{ 'is-zero': isZero(entry) }"
      >
        <span class="doc-flow-qty-plan__row-id">#{{ entry.source_id }}</span>
        <label>
          <span>本次</span>
          <input
            type="number"
            min="0"
            :value="entry.quantity"
            :data-test="`qty-input-${entry.source_id}`"
            @input="onQtyInput(entry, $event)"
          >
        </label>
        <label>
          <span>未结量</span>
          <span :data-test="`qty-remaining-${entry.source_id}`">{{ entry.remaining }}</span>
        </label>
        <span v-if="isZero(entry)" class="doc-flow-qty-plan__zero" :data-test="`qty-zero-${entry.source_id}`">零数量不提交</span>
      </div>
    </div>

    <div v-if="partialEntries.length" class="doc-flow-qty-plan__partial" data-test="partial-section">
      <span data-test="partial-hint">
        存在部分剩余（{{ partialEntries.length }} 行本次数量小于未结量），请确认是否部分派生
      </span>
      <label>
        <input
          v-model="partialConfirmed"
          type="checkbox"
          data-test="partial-confirm"
        >
        确认部分派生
      </label>
    </div>

    <div v-if="loading" class="doc-flow-qty-plan__loading" data-test="qty-plan-loading">试算中...</div>
    <div v-if="simulateError" class="doc-flow-qty-plan__error" data-test="qty-plan-error">
      <span>{{ errorMessage(simulateError) }}</span>
      <span v-if="errorFixHint(simulateError)" data-test="fix-hint">{{ errorFixHint(simulateError) }}</span>
    </div>

    <div v-if="bulkEditableHeadFields.length && groups.length" class="doc-flow-qty-plan__bulk" data-test="group-bulk-head">
      <label v-for="field in bulkEditableHeadFields" :key="field.field">
        <span>批量填充 {{ field.label || field.field }}</span>
        <input
          :type="inputType(field)"
          :value="bulkHead[field.field] ?? ''"
          :data-test="`bulk-head-${field.field}`"
          @input="onBulkHeadInput(field, $event)"
        >
      </label>
      <button type="button" data-test="bulk-head-apply" @click="applyBulkHead">
        应用到所有包含组
      </button>
    </div>

    <div v-if="groups.length" class="doc-flow-qty-plan__groups" data-test="qty-groups">
      <section
        v-for="group in groups"
        :key="group.group_key"
        class="doc-flow-qty-plan__group"
        data-test="qty-group"
        :data-group-key="group.group_key"
        :class="{
          'is-excluded': group.excluded,
          'is-failed': failureLocation && failureLocation.group_key === group.group_key
        }"
      >
        <header class="doc-flow-qty-plan__group-header">
          <span class="doc-flow-qty-plan__group-key" data-test="group-key">{{ group.group_key }}</span>
          <label v-if="canOverrideHead">
            <input
              type="checkbox"
              data-test="group-exclude"
              :checked="overrideFor(group.group_key).exclude === true"
              @change="onExcludeToggle(group.group_key, $event)"
            >
            排除本组
          </label>
        </header>

        <div v-if="group.split_key_values && Object.keys(group.split_key_values).length" class="doc-flow-qty-plan__split">
          <span
            v-for="(value, field) in group.split_key_values"
            :key="field"
            data-test="group-split-key"
            :data-field="field"
          >{{ field }}={{ value }}</span>
        </div>

        <div class="doc-flow-qty-plan__group-stats">
          <span>行数：<b data-test="group-row-count">{{ group.row_count }}</b></span>
          <span>数量合计：<b data-test="group-qty-total">{{ group.quantity_total }}</b></span>
        </div>

        <div
          v-if="groupTargetFields(group).length"
          class="doc-flow-qty-plan__group-target-fields"
          data-test="group-target-fields"
        >
          <span
            v-for="item in groupTargetFields(group)"
            :key="item.field"
            data-test="group-target-field"
            :data-field="item.field"
          >{{ item.label }}：{{ item.value }}</span>
        </div>

        <div v-if="group.warnings && group.warnings.length" class="doc-flow-qty-plan__warnings">
          <div
            v-for="(warn, idx) in group.warnings"
            :key="idx"
            data-test="group-warning"
          >{{ warn.message || warn.code }}</div>
        </div>

        <div v-if="editableHeadFields.length" class="doc-flow-qty-plan__group-head">
          <label v-for="field in editableHeadFields" :key="field.field">
            <span>{{ field.label || field.field }}</span>
            <input
              :type="inputType(field)"
              :value="overrideFor(group.group_key).head?.[field.field] ?? ''"
              :data-test="`group-head-${field.field}`"
              :data-group-key="group.group_key"
              @input="onHeadOverrideInput(group.group_key, field, $event)"
            >
          </label>
        </div>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { runSimulate } from '@/services/domain/X1/docFlowService'
import { errorFixHint, errorMessage } from './deriveGuards'

const props = defineProps({
  rule: { type: Object, required: true },
  rows: { type: Array, default: () => [] },
  mode: { type: String, default: 'create' },
  target: { type: Object, default: () => ({ mode: 'create' }) },
  failureLocation: { type: Object, default: null }
})

const emit = defineEmits(['payload-change', 'state-change'])

const entries = ref([])
const groupOverrides = reactive({})
const bulkHead = reactive({})
const partialConfirmed = ref(false)
const simulation = ref(null)
const loading = ref(false)
const simulateError = ref(null)
let seq = 0
let knownGroupKeys = null

function rowKey(row) {
  return `${row?.source_id ?? ''}::${row?.source_item ?? ''}`
}

function initialQuantity(row) {
  const remaining = row?.remaining ?? row?.open_qty ?? row?.quantity
  if (remaining === undefined || remaining === null || remaining === '') return ''
  const num = Number(remaining)
  return Number.isNaN(num) ? '' : num
}

watch(
  () => props.rows,
  (rows) => {
    const prev = new Map((entries.value || []).map((entry) => [entry.key, entry]))
    entries.value = (rows || []).map((row) => {
      const key = rowKey(row)
      const existing = prev.get(key)
      return {
        key,
        source_id: row.source_id,
        source_item: row.source_item ?? '',
        row,
        remaining: row.remaining ?? row.open_qty ?? row.quantity ?? '',
        quantity: existing ? existing.quantity : initialQuantity(row)
      }
    })
  },
  { immediate: true, deep: true }
)

function toNumber(value) {
  if (value === '' || value === null || value === undefined) return NaN
  const num = Number(value)
  return Number.isNaN(num) ? NaN : num
}

function isZero(entry) {
  const num = toNumber(entry.quantity)
  return !Number.isNaN(num) && num === 0
}

function includedEntries() {
  return entries.value.filter((entry) => {
    const num = toNumber(entry.quantity)
    return !Number.isNaN(num) && num > 0
  })
}

const partialEntries = computed(() => entries.value.filter((entry) => {
  const remaining = toNumber(entry.remaining)
  if (Number.isNaN(remaining) || remaining <= 0) return false
  const qty = toNumber(entry.quantity)
  if (Number.isNaN(qty)) return true
  return qty < remaining
}))

const needPartialConfirm = computed(() => partialEntries.value.length > 0 && !partialConfirmed.value)

watch(
  () => entries.value.map((entry) => [entry.key, entry.quantity]),
  () => { partialConfirmed.value = false }
)

function headFields() {
  return props.rule?.target_fields?.head || []
}

function editableHeadFieldsComputed() {
  if (props.mode === 'append') return []
  return headFields().filter((field) => field && field.editable !== false && field.readonly !== true)
}

const editableHeadFields = computed(editableHeadFieldsComputed)
const canOverrideHead = computed(() => editableHeadFieldsComputed().length > 0)

const splitFieldNames = computed(() => {
  const keys = new Set()
  for (const group of (simulation.value?.groups || [])) {
    for (const field of Object.keys(group.split_key_values || {})) keys.add(field)
  }
  return keys
})

// 共享头字段（非 split 分组差异字段）可顶部批量填充到所有包含组
const bulkEditableHeadFields = computed(() => editableHeadFields.value
  .filter((field) => !splitFieldNames.value.has(field.field)))

function onBulkHeadInput(field, event) {
  bulkHead[field.field] = event.target.value
}

function applyBulkHead() {
  const patch = {}
  for (const field of bulkEditableHeadFields.value) {
    const value = bulkHead[field.field]
    if (value === undefined || value === null || String(value).trim() === '') continue
    patch[field.field] = value
  }
  if (!Object.keys(patch).length) return
  for (const group of groups.value) {
    if (group.excluded) continue
    setOverride(group.group_key, { head: { ...patch } })
  }
}

function formatTargetValue(value) {
  if (value === null || value === undefined) return '-'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function targetFieldLabel(field) {
  const all = [
    ...(props.rule?.target_fields?.line || []),
    ...(props.rule?.target_fields?.head || []),
  ]
  const matched = all.find((item) => String(item?.field) === String(field))
  return matched?.label || matched?.name || field
}

// 合并/聚合后的目标行字段值完全来自服务端 simulate，前端只展示不重算
function groupTargetFields(group) {
  const fields = group?.target_fields
  if (!fields || typeof fields !== 'object') return []
  return Object.entries(fields).map(([field, value]) => ({
    field,
    label: targetFieldLabel(field),
    value: formatTargetValue(value),
  }))
}

function inputType(field) {
  const t = String(field?.type || '').toLowerCase()
  return ['int', 'integer', 'number', 'decimal', 'float', 'numeric'].some((k) => t.includes(k))
    ? 'number'
    : 'text'
}

function overrideFor(groupKey) {
  return groupOverrides[groupKey] || { head: {}, exclude: false }
}

function setOverride(groupKey, patch) {
  const current = overrideFor(groupKey)
  const next = {
    head: { ...(current.head || {}), ...(patch.head || {}) },
    exclude: patch.exclude !== undefined ? patch.exclude : current.exclude === true
  }
  if (patch.head) {
    for (const [key, value] of Object.entries(patch.head)) {
      if (value === undefined || value === null || String(value).trim() === '') {
        delete next.head[key]
      }
    }
  }
  const empty = !next.exclude && Object.keys(next.head).length === 0
  if (empty) delete groupOverrides[groupKey]
  else groupOverrides[groupKey] = next
}

function onQtyInput(entry, event) {
  entry.quantity = event.target.value
}

function onExcludeToggle(groupKey, event) {
  setOverride(groupKey, { exclude: event.target.checked })
}

function onHeadOverrideInput(groupKey, field, event) {
  setOverride(groupKey, { head: { [field.field]: event.target.value } })
}

function sanitizedGroupOverrides() {
  const knownKeys = knownGroupKeys
  const allowed = new Set(editableHeadFields.value.map((field) => field.field))
  const out = []
  for (const [groupKey, config] of Object.entries(groupOverrides)) {
    if (knownKeys && !knownKeys.has(String(groupKey))) continue
    const head = {}
    for (const [field, value] of Object.entries(config.head || {})) {
      if (!allowed.has(field)) continue
      if (value === undefined || value === null || String(value).trim() === '') continue
      head[field] = value
    }
    const item = { group_key: groupKey }
    if (Object.keys(head).length) item.head = head
    if (config.exclude === true) item.exclude = true
    if (item.head || item.exclude === true) out.push(item)
  }
  return out
}

function buildPayload() {
  const target = { ...(props.target || {}) }
  if (!target.mode) target.mode = props.mode
  const sources = includedEntries().map((entry) => {
    const source = {
      source_id: entry.source_id,
      quantity: toNumber(entry.quantity)
    }
    if (entry.source_item !== '') source.source_item = entry.source_item
    return source
  })
  return {
    rule_id: props.rule?.rule_id,
    mode: props.mode,
    target,
    sources,
    group_overrides: sanitizedGroupOverrides()
  }
}

const payload = computed(buildPayload)

function emitState(extra = {}) {
  const state = {
    payload: payload.value,
    simulation: simulation.value,
    loading: loading.value,
    error: simulateError.value,
    needPartialConfirm: needPartialConfirm.value,
    partial: partialEntries.value.length > 0,
    partialConfirmed: partialConfirmed.value,
    ...extra
  }
  emit('state-change', state)
  emit('payload-change', state)
}

async function recompute() {
  const current = ++seq
  const currentPayload = JSON.parse(JSON.stringify(payload.value))
  if (!currentPayload.sources.length) {
    simulation.value = null
    simulateError.value = null
    loading.value = false
    emitState()
    return
  }
  loading.value = true
  simulateError.value = null
  emitState()
  try {
    const data = await runSimulate(currentPayload)
    if (current !== seq) return
    knownGroupKeys = data?.groups
      ? new Set(data.groups.map((group) => String(group.group_key)))
      : null
    simulation.value = data || null
  } catch (err) {
    if (current !== seq) return
    simulation.value = null
    simulateError.value = err
  } finally {
    if (current === seq) loading.value = false
  }
  if (current === seq) emitState()
}

watch(payload, () => { recompute() }, { deep: true, immediate: true })

watch(partialConfirmed, () => { emitState() })

const groups = computed(() => simulation.value?.groups || [])

defineExpose({ recompute, payload, groupOverrides })
</script>

<style scoped lang="scss">
.doc-flow-qty-plan {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 8px 0;
  font-size: 12px;
}

.doc-flow-qty-plan__rows-title {
  margin-bottom: 4px;
  color: var(--color-text-secondary);
}

.doc-flow-qty-plan__row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 2px 0;

  label {
    display: flex;
    align-items: center;
    gap: 4px;
  }

  input {
    width: 80px;
  }

  &.is-zero {
    color: var(--color-text-tertiary);
  }
}

.doc-flow-qty-plan__zero {
  color: var(--color-warning, #b88230);
}

.doc-flow-qty-plan__partial {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--color-warning-light, #fdf6ec);
  color: var(--color-warning, #b88230);

  label {
    display: flex;
    align-items: center;
    gap: 4px;
  }
}

.doc-flow-qty-plan__bulk {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--color-bg-secondary, #f5f5f5);

  label {
    display: flex;
    align-items: center;
    gap: 4px;
  }

  input {
    width: 120px;
  }
}

.doc-flow-qty-plan__loading,
.doc-flow-qty-plan__error {
  color: var(--color-text-tertiary);
}

.doc-flow-qty-plan__error {
  color: var(--color-danger, #d03050);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.doc-flow-qty-plan__groups {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.doc-flow-qty-plan__group {
  border: 1px solid var(--color-border-light, #e5e7eb);
  border-radius: 6px;
  padding: 6px 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;

  &.is-excluded {
    opacity: 0.6;
    background: var(--color-bg-secondary, #f5f5f5);
  }

  &.is-failed {
    border-color: var(--color-danger, #d03050);
  }
}

.doc-flow-qty-plan__group-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;

  label {
    display: flex;
    align-items: center;
    gap: 4px;
  }
}

.doc-flow-qty-plan__group-key {
  font-weight: 600;
}

.doc-flow-qty-plan__split,
.doc-flow-qty-plan__group-stats,
.doc-flow-qty-plan__group-head {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  color: var(--color-text-secondary);

  label {
    display: flex;
    align-items: center;
    gap: 4px;
  }

  input {
    width: 110px;
  }
}

.doc-flow-qty-plan__warnings {
  color: var(--color-warning, #b88230);
}

.doc-flow-qty-plan__group-target-fields {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  color: var(--color-text-secondary);
  font-size: 12px;
}
</style>
