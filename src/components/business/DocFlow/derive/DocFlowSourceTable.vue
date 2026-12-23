<template>
  <div class="doc-flow-source-table" data-test="source-table">
    <div v-if="direction === 'append'" class="doc-flow-source-table__note" data-test="append-draft-note">
      追加仅新增目标行，不修改已有行
    </div>

    <div v-if="error" class="doc-flow-source-table__error" data-test="source-error">
      <span data-test="source-error-message">{{ errorMessage(error) }}</span>
      <span v-if="errorFixHint(error)" class="doc-flow-source-table__hint" data-test="fix-hint">
        {{ errorFixHint(error) }}
      </span>
    </div>

    <div class="doc-flow-source-table__filters">
      <label v-for="col in columns" :key="col.field" class="doc-flow-source-table__filter">
        <span>{{ col.label || col.field }}</span>
        <input
          :data-test="`filter-${col.field}`"
          :value="filterInputs[col.field] || ''"
          type="text"
          @input="filterInputs[col.field] = $event.target.value"
          @keyup.enter="applyFilters"
        >
      </label>
      <button type="button" data-test="source-filter-apply" @click="applyFilters">查询</button>
    </div>

    <div v-if="loading" class="doc-flow-source-table__loading" data-test="source-loading">
      加载中...
    </div>
    <div v-else-if="!rows.length" class="doc-flow-source-table__empty" data-test="source-empty">
      暂无可选上游行
    </div>
    <table v-else class="doc-flow-source-table__table">
      <thead>
        <tr>
          <th>选择</th>
          <th v-for="col in columns" :key="col.field">{{ col.label || col.field }}</th>
          <th>数量</th>
          <th>已生成</th>
          <th>未结量</th>
          <th>状态</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="row in rows"
          :key="row.source_id"
          data-test="source-row"
          :data-source-id="row.source_id"
          :class="{ 'is-blocked': isBlockedRow(row) }"
        >
          <td>
            <input
              type="checkbox"
              :data-test="`source-checkbox-${row.source_id}`"
              :checked="isSelected(row)"
              :disabled="isBlockedRow(row)"
              @change="onToggleRow(row, $event)"
            >
          </td>
          <td v-for="col in columns" :key="col.field">{{ cellValue(row, col.field) }}</td>
          <td>{{ row.quantity ?? '' }}</td>
          <td>{{ row.consumed_qty ?? '' }}</td>
          <td>{{ row.remaining ?? row.open_qty ?? '' }}</td>
          <td>
            <span
              v-if="row.blocked_reason"
              class="doc-flow-source-table__row-reason"
              data-test="row-blocked-reason"
            >{{ row.blocked_reason }}</span>
          </td>
        </tr>
      </tbody>
    </table>

    <div class="doc-flow-source-table__pager" data-test="source-pager">
      <span data-test="pager-total">{{ total }}</span>
      <button type="button" data-test="prev-page" :disabled="page <= 1 || loading" @click="goPage(page - 1)">
        上一页
      </button>
      <span data-test="current-page">{{ page }}</span>
      <button type="button" data-test="next-page" :disabled="page >= pageCount || loading" @click="goPage(page + 1)">
        下一页
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { fetchSources } from '@/services/domain/X1/docFlowService'
import {
  errorFixHint, errorMessage, selectionModeForDirection
} from './deriveGuards'

const props = defineProps({
  rule: { type: Object, required: true },
  direction: { type: String, default: 'push' },
  objectType: { type: String, default: '' },
  targetId: { type: [String, Number], default: '' },
  headContext: { type: Object, default: null },
  preselectedIds: { type: Array, default: () => [] },
  pageSize: { type: Number, default: 20 }
})

const emit = defineEmits(['selection-change'])

const rows = ref([])
const columns = ref([])
const total = ref(0)
const page = ref(1)
const pageSizeRef = ref(props.pageSize)
const filterInputs = ref({})
const selectedMap = ref({})
const loading = ref(false)
const error = ref(null)
let seq = 0

const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSizeRef.value)))

function isBlockedRow(row) {
  return row?.already_linked === true || row?.eligible === false
}

function rowKey(row) {
  return String(row?.source_id ?? '')
}

function isSelected(row) {
  return Object.prototype.hasOwnProperty.call(selectedMap.value, rowKey(row))
}

function cellValue(row, field) {
  if (row?.[field] !== undefined && row?.[field] !== null) return row[field]
  const v = row?.values?.[field]
  return v === undefined || v === null ? '' : v
}

function buildPayload() {
  const payload = {
    mode: selectionModeForDirection(props.direction),
    page: page.value,
    page_size: pageSizeRef.value
  }
  const filters = {}
  for (const [key, value] of Object.entries(filterInputs.value || {})) {
    const trimmed = String(value ?? '').trim()
    if (trimmed) filters[key] = trimmed
  }
  if (Object.keys(filters).length) payload.filters = filters
  if (props.direction === 'pull' || props.direction === 'append') {
    if (props.objectType) payload.target_bo = props.objectType
  }
  if (props.direction === 'append' && props.targetId !== '' && props.targetId != null) {
    payload.target_id = props.targetId
  }
  // [S9-U2] append 传目标头上下文，供服务端执行前置条件/头字段一致性过滤
  if (props.direction === 'append' && props.headContext
      && Object.keys(props.headContext).length) {
    payload.head_context = { ...props.headContext }
  }
  return payload
}

function emitSelection() {
  emit('selection-change', Object.values(selectedMap.value))
}

function applyPreselected() {
  const wanted = new Set((props.preselectedIds || []).map((id) => String(id)))
  if (!wanted.size) return
  let changed = false
  const next = { ...selectedMap.value }
  for (const row of rows.value) {
    const key = rowKey(row)
    if (wanted.has(key) && !isBlockedRow(row) && !next[key]) {
      next[key] = row
      changed = true
    }
  }
  if (changed) {
    selectedMap.value = next
    emitSelection()
  }
}

async function load() {
  if (!props.rule?.rule_id) return
  const current = ++seq
  loading.value = true
  error.value = null
  try {
    const data = await fetchSources(props.rule.rule_id, buildPayload())
    if (current !== seq) return
    rows.value = data?.items || []
    columns.value = data?.columns?.length
      ? data.columns
      : (props.rule?.source_columns || [])
    total.value = Number(data?.total ?? rows.value.length)
    if (data?.page) page.value = Number(data.page)
    if (data?.page_size) pageSizeRef.value = Number(data.page_size)
    applyPreselected()
  } catch (err) {
    if (current !== seq) return
    error.value = err
    rows.value = []
    total.value = 0
  } finally {
    if (current === seq) loading.value = false
  }
}

function resetAndLoad() {
  seq += 1
  rows.value = []
  columns.value = []
  total.value = 0
  page.value = 1
  filterInputs.value = {}
  selectedMap.value = {}
  error.value = null
  emitSelection()
  load()
}

function applyFilters() {
  page.value = 1
  load()
}

function goPage(next) {
  const target = Math.min(Math.max(1, next), pageCount.value)
  if (target === page.value) return
  page.value = target
  load()
}

function onToggleRow(row, event) {
  if (isBlockedRow(row)) return
  const key = rowKey(row)
  const next = { ...selectedMap.value }
  if (event.target.checked) next[key] = row
  else delete next[key]
  selectedMap.value = next
  emitSelection()
}

watch(
  () => [props.rule?.rule_id, props.direction, props.objectType, props.targetId, props.headContext],
  () => { resetAndLoad() },
  { immediate: true }
)

watch(
  () => props.preselectedIds,
  () => { applyPreselected() }
)

defineExpose({ reload: load, getSelectedRows: () => Object.values(selectedMap.value) })
</script>

<style scoped lang="scss">
.doc-flow-source-table {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.doc-flow-source-table__note {
  font-size: 12px;
  color: var(--color-text-secondary);
}

.doc-flow-source-table__error {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--color-danger-light, #fef0f0);
  color: var(--color-danger, #d03050);
  font-size: 12px;
}

.doc-flow-source-table__hint {
  color: inherit;
}

.doc-flow-source-table__filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 12px;

  input {
    width: 110px;
    margin-left: 4px;
  }
}

.doc-flow-source-table__table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;

  th,
  td {
    padding: 4px 6px;
    border-bottom: 1px solid var(--color-border-light, #e5e7eb);
    text-align: left;
  }

  tr.is-blocked {
    color: var(--color-text-tertiary);
    background: var(--color-bg-secondary, #f5f5f5);
  }
}

.doc-flow-source-table__row-reason {
  color: var(--color-danger, #d03050);
}

.doc-flow-source-table__pager {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}
</style>
