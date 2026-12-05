<template>
  <div class="analytics-board">
    <slot name="filters" :filters="filters" :model="model" />

    <div v-if="state === 'loading'" class="analytics-board__state">
      <span class="analytics-board__spinner" />
      <span class="analytics-board__state-text">分析数据加载中…</span>
    </div>

    <div v-else-if="state === 'error'" class="analytics-board__state analytics-board__state--error">
      <p class="analytics-board__state-text">{{ errorMessage }}</p>
      <p class="analytics-board__state-detail">{{ errorCode }}</p>
      <button type="button" class="analytics-board__retry" @click="reload">重试</button>
    </div>

    <div v-else-if="state === 'empty'" class="analytics-board__state">
      <p class="analytics-board__state-text">{{ emptyMessage }}</p>
      <p v-if="filteredOut" class="analytics-board__state-detail">合计为 0，说明当前筛选条件把数据全部过滤掉了</p>
    </div>

    <div v-else class="analytics-board__content">
      <div v-if="refreshing" class="analytics-board__refreshing">刷新中…</div>

      <AnalyticsKpi v-if="showKpis && kpiItems.length" :items="kpiItems" />

      <AnalyticsChart
        v-if="resolvedChartType !== 'none' && chartItems.length"
        :items="chartItems"
        :type="resolvedChartType"
        :truncated="chartTruncated"
        @item-click="handleChartClick"
      />

      <div class="analytics-board__toolbar">
        <button
          v-if="!readOnly"
          type="button"
          class="analytics-board__export"
          :disabled="!rows.length"
          @click="exportCsv"
        >导出 CSV</button>
        <span v-if="truncated" class="analytics-board__hint">
          结果已截断（单次上限 {{ limit }} 行）
        </span>
      </div>

      <AnalyticsTable
        :rows="rows"
        :dimensions="dimensionDefs"
        :measures="measureDefs"
        @cell-click="handleCellClick"
      />
      <p v-if="!rows.length" class="analytics-board__state-detail">未选择分组维度，仅展示合计</p>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import AnalyticsKpi from './AnalyticsKpi.vue'
import AnalyticsTable from './AnalyticsTable.vue'
import AnalyticsChart from './AnalyticsChart.vue'
import {
  buildLevelQueries,
  composeRows,
  dateStamp,
  formatMetric,
  getModel,
  normalizeOlapResponse,
  queryOlap,
  toCsv,
} from '@/services/integration/analyticsService'

const MAX_DIMENSIONS = 3

const props = defineProps({
  objectType: { type: String, required: true },
  /** v-model:filters，键 = dimension id */
  filters: { type: Object, default: () => ({}) },
  /** 受控维度；缺省取 board.default_dimensions */
  dimensions: { type: Array, default: () => [] },
  /** 受控度量；缺省取 board.default_measures */
  measures: { type: Array, default: () => [] },
  /** ui_view_config.analytics_board */
  board: { type: Object, default: () => ({}) },
  showKpis: { type: Boolean, default: true },
  /** bar|line|none；缺省取配置 */
  chartType: { type: String, default: '' },
  pageSize: { type: Number, default: 100 },
  exportFilename: { type: String, default: '' },
  /** (row, dimensionId) => RouteLocationRaw | null */
  drillTo: { type: Function, default: null },
  readOnly: { type: Boolean, default: false },
})

const emit = defineEmits(['update:filters', 'drill', 'row-click', 'error'])

const router = useRouter()

const state = ref('loading')
const refreshing = ref(false)
const model = ref(null)
const rows = ref([])
const totals = ref(null)
const firstLevelRows = ref([])
const truncated = ref(false)
const limit = ref(props.pageSize)
const errorMessage = ref('')
const errorCode = ref('')

const modelDimensions = computed(() => model.value?.dimensions || [])
const modelMeasures = computed(() => model.value?.measures || [])

const activeDimensionIds = computed(() => {
  const controlled = props.dimensions || []
  const configured = props.board?.default_dimensions || []
  const source = controlled.length ? controlled : configured
  const declared = new Set(modelDimensions.value.map((d) => d.id))
  const picked = source.filter((id) => declared.has(id))
  return (picked.length ? picked : source).slice(0, MAX_DIMENSIONS)
})

const activeMeasureIds = computed(() => {
  const controlled = props.measures || []
  const configured = props.board?.default_measures || []
  const source = controlled.length ? controlled : configured
  const declared = new Set(modelMeasures.value.map((m) => m.id))
  const picked = source.filter((id) => declared.has(id))
  if (picked.length) return picked
  return modelMeasures.value.slice(0, 2).map((m) => m.id)
})

const dimensionDefs = computed(() => {
  const map = new Map(modelDimensions.value.map((d) => [d.id, d]))
  return activeDimensionIds.value.map((id) => map.get(id) || { id, display_name: id })
})

const measureDefs = computed(() => {
  const map = new Map(modelMeasures.value.map((m) => [m.id, m]))
  return activeMeasureIds.value.map((id) => map.get(id) || { id, display_name: id })
})

const resolvedChartType = computed(() => props.chartType || props.board?.chart || 'bar')
const exportFilename = computed(() => props.exportFilename || props.board?.export_filename || '分析结果')

const filteredOut = computed(() => {
  if (!totals.value) return false
  return activeMeasureIds.value.every((id) => {
    const value = totals.value[id]
    return value === null || value === undefined || value === '' || Number(value) === 0
  })
})

const emptyMessage = computed(() => (filteredOut.value ? '当前筛选条件无匹配数据' : '暂无数据'))

const kpiItems = computed(() => {
  const configured = (props.board?.kpis || []).filter((id) => measureDefs.value.some((m) => m.id === id))
  const ids = (configured.length ? configured : activeMeasureIds.value).slice(0, 4)
  return ids.map((id) => {
    const def = measureDefs.value.find((m) => m.id === id) || { id, display_name: id }
    return {
      id,
      label: def.display_name || id,
      value: formatMetric(totals.value?.[id], def.format),
    }
  })
})

const chartItems = computed(() => {
  const measure = activeMeasureIds.value[0]
  const dimension = activeDimensionIds.value[0]
  if (!measure || !dimension) return []
  return firstLevelRows.value
    .map((row) => ({ label: String(row[dimension] ?? '—'), value: Number(row[measure] || 0), row }))
    .sort((a, b) => b.value - a.value)
    .slice(0, props.pageSize)
})

const chartTruncated = computed(() => chartItems.value.length < firstLevelRows.value.length)

function toError(payload) {
  return {
    code: payload?.code || 'QUERY_FAILED',
    message: payload?.message || '分析数据加载失败',
    traceId: payload?.traceId || '',
  }
}

function fail(error) {
  state.value = 'error'
  rows.value = []
  totals.value = null
  firstLevelRows.value = []
  errorMessage.value = error.message
  errorCode.value = error.traceId ? `${error.code} · ${error.traceId}` : error.code
  emit('error', error)
}

async function loadModel() {
  const res = await getModel(props.objectType)
  if (!res || res.success === false) {
    throw toError(res)
  }
  model.value = res.data || null
}

async function load() {
  if (!props.objectType) return
  const keepData = state.value === 'ready' || state.value === 'empty'
  if (keepData) {
    refreshing.value = true
  } else {
    state.value = 'loading'
    rows.value = []
    totals.value = null
  }

  try {
    if (!model.value) await loadModel()

    const dims = activeDimensionIds.value
    const measureIds = activeMeasureIds.value
    const levels = buildLevelQueries(dims)

    const responses = await Promise.all(levels.map((levelDims) => queryOlap(props.objectType, {
      dimensions: levelDims,
      measures: measureIds,
      filters: props.filters || {},
      limit: props.pageSize,
    })))

    const normalized = responses.map(normalizeOlapResponse)
    const failed = normalized.find((item) => !item.ok)
    if (failed) {
      fail(failed.error)
      return
    }

    const composed = composeRows(
      normalized.map((item, index) => ({ dimensions: levels[index], rows: item.rows })),
      dims
    )
    rows.value = composed.rows
    totals.value = composed.totals
    firstLevelRows.value = normalized.length > 1 ? normalized[1].rows : []
    truncated.value = normalized.some((item) => Boolean(item.meta?.truncated))
    limit.value = normalized[normalized.length - 1]?.meta?.limit || props.pageSize
    state.value = composed.rows.length ? 'ready' : 'empty'
  } catch (error) {
    fail(error?.code ? error : toError(error))
  } finally {
    refreshing.value = false
  }
}

function reload() {
  load()
}

function emitDrill(row, dimensionId, value) {
  emit('row-click', row)
  if (props.readOnly) return
  const target = props.drillTo ? props.drillTo(row, dimensionId) : null
  if (target) {
    router?.push(target)
    return
  }
  emit('drill', { dimension: dimensionId, value, row })
}

function handleCellClick({ row, dimension }) {
  if (!row || row.__type !== 'detail' || !dimension) return
  emitDrill(row, dimension.id, row[dimension.id])
}

function handleChartClick(item) {
  if (!item?.row) return
  const dimensionId = activeDimensionIds.value[0]
  if (!dimensionId) return
  emitDrill(item.row, dimensionId, item.row[dimensionId])
}

function exportCsv() {
  const csv = toCsv(rows.value, dimensionDefs.value, measureDefs.value)
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `${exportFilename.value}_${dateStamp()}.csv`
  link.click()
  URL.revokeObjectURL(url)
}

onMounted(load)

watch(
  () => [props.objectType, props.filters, props.dimensions, props.measures, props.board],
  (current, previous) => {
    if (!previous) return
    if (current[0] !== previous[0]) model.value = null
    load()
  },
  { deep: true }
)

defineExpose({ reload })
</script>

<style scoped>
.analytics-board {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md, 12px);
}

.analytics-board__content {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md, 12px);
}

.analytics-board__refreshing {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding-top: 16px;
  font-size: 12px;
  color: var(--color-text-secondary, #6b7280);
  background: rgba(255, 255, 255, 0.6);
}

.analytics-board__toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--spacing-md, 12px);
}

.analytics-board__export {
  padding: 4px 12px;
  font-size: 13px;
  color: var(--color-text-primary, #111827);
  background: var(--color-bg-container, #fff);
  border: 1px solid var(--color-border, #e5e7eb);
  border-radius: var(--radius-sm, 4px);
  cursor: pointer;
}

.analytics-board__export:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.analytics-board__hint {
  font-size: 12px;
  color: var(--color-warning, #d97706);
}

.analytics-board__state {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 40px 16px;
  color: var(--color-text-secondary, #6b7280);
}

.analytics-board__state--error {
  color: var(--color-error, #dc2626);
}

.analytics-board__state-text {
  margin: 0;
  font-size: 14px;
  color: var(--color-text-primary, #111827);
}

.analytics-board__state-detail {
  margin: 0;
  font-size: 12px;
  color: var(--color-text-secondary, #6b7280);
}

.analytics-board__state--error .analytics-board__state-text {
  color: var(--color-error, #dc2626);
}

.analytics-board__retry {
  padding: 4px 16px;
  font-size: 13px;
  color: var(--color-primary, #2563eb);
  background: transparent;
  border: 1px solid currentColor;
  border-radius: var(--radius-sm, 4px);
  cursor: pointer;
}

.analytics-board__spinner {
  width: 20px;
  height: 20px;
  border: 2px solid var(--color-border, #e5e7eb);
  border-top-color: var(--color-primary, #2563eb);
  border-radius: 50%;
  animation: analytics-spin 0.8s linear infinite;
}

@keyframes analytics-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>