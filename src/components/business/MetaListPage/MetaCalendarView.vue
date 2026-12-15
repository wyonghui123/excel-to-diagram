<template>
  <div class="meta-calendar-view" data-test="meta-calendar-view" v-loading="loading">
    <div v-if="showTruncated" class="meta-calendar-view__hint" data-test="calendar-truncated">
      已加载 {{ rows.length }} 条 / 共 {{ total }} 条，请收窄筛选以显示全部
    </div>
    <div class="meta-calendar-view__bar">
      <div class="meta-calendar-view__nav">
        <el-button size="small" data-test="calendar-prev" @click="shift(-1)">‹</el-button>
        <el-button size="small" data-test="calendar-today" @click="today">今天</el-button>
        <el-button size="small" data-test="calendar-next" @click="shift(1)">›</el-button>
        <span class="meta-calendar-view__range" data-test="calendar-range">{{ rangeLabel }}</span>
      </div>
      <div class="meta-calendar-view__tools">
        <el-input
          v-for="field in textFilterFields"
          :key="field.key"
          :model-value="filters[field.key]"
          :placeholder="field.title || field.key"
          clearable
          size="small"
          class="meta-calendar-view__filter"
          :data-test="`calendar-filter-${field.key}`"
          @change="(value) => onFilterChange(field, value)"
        />
        <el-select
          v-for="field in selectFilterFields"
          :key="field.key"
          :model-value="filters[field.key]"
          :placeholder="field.title || field.key"
          clearable
          size="small"
          class="meta-calendar-view__filter"
          :data-test="`calendar-filter-${field.key}`"
          @update:model-value="(value) => onFilterChange(field, value)"
        >
          <el-option
            v-for="option in optionsOf(field)"
            :key="option.value"
            :label="option.label"
            :value="option.value"
          />
        </el-select>
        <el-radio-group v-model="mode" size="small" @update:model-value="onModeChange">
          <el-radio-button value="month">月</el-radio-button>
          <el-radio-button value="week">周</el-radio-button>
        </el-radio-group>
      </div>
    </div>

    <div class="meta-calendar-view__weekdays">
      <span v-for="label in WEEKDAYS" :key="label">{{ label }}</span>
    </div>

    <div
      class="meta-calendar-view__grid"
      :class="{ 'meta-calendar-view__grid--week': mode === 'week' }"
    >
      <div
        v-for="cell in cells"
        :key="cell.key"
        class="calendar-cell"
        :class="{ 'calendar-cell--muted': !cell.inMonth, 'calendar-cell--today': cell.isToday }"
        data-test="calendar-cell"
        :data-date="cell.key"
      >
        <span class="calendar-cell__day">{{ cell.day }}</span>
        <div class="calendar-cell__events">
          <button
            v-for="row in eventsOf(cell.key)"
            :key="row[rowKey]"
            type="button"
            class="calendar-event"
            data-test="calendar-event"
            @click="$emit('event-click', row)"
          >
            <span v-if="mode === 'week'" class="calendar-event__time">{{ timeOf(row) }}</span>
            <span class="calendar-event__title">{{ eventTitle(row) }}</span>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * MetaCalendarView - 通用日历视图（月 / 周）
 *
 * [B2 §5.3 ②③ 2026-12-14] spec §4.3：
 * - B1 单份数据：消费列表 data，不重新请求；
 * - B8 筛选：filter_fields 写回既有 filters（与表格同源）；日期区间仅前端落格；
 * - B9 详情：事件点击走同一详情入口（父组件 handleBusinessKeyClick）。
 */
import { computed, ref, watch } from 'vue'
import {
  buildMonthCells,
  buildWeekCells,
  calendarRangeLabel,
  currentAnchor,
  dateKey,
  groupRowsByDate,
  parseDateTime,
  shiftAnchor
} from '@/services/meta/listViewService'

defineOptions({ name: 'MetaCalendarView' })

const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

const props = defineProps({
  /** 已掩码的列表行（与表格同一份数据） */
  rows: { type: Array, default: () => [] },
  dateField: { type: String, required: true },
  endField: { type: String, default: '' },
  titleField: { type: String, default: '' },
  defaultView: { type: String, default: 'month' },
  anchor: { type: String, default: '' },
  /** [{key,title,type,options}]：引用 list.filters 的既有 key */
  filterFields: { type: Array, default: () => [] },
  filters: { type: Object, default: () => ({}) },
  rowKey: { type: String, default: 'id' },
  loading: { type: Boolean, default: false },
  total: { type: Number, default: 0 }
})

const emit = defineEmits(['event-click', 'anchor-change', 'view-change', 'filter-change'])

const mode = ref(props.defaultView === 'week' ? 'week' : 'month')

watch(() => props.defaultView, (value) => {
  mode.value = value === 'week' ? 'week' : 'month'
})

const effectiveAnchor = computed(() => props.anchor || currentAnchor())
const cells = computed(() => (
  mode.value === 'week'
    ? buildWeekCells(effectiveAnchor.value)
    : buildMonthCells(effectiveAnchor.value)
))
const eventsByDate = computed(() => groupRowsByDate(props.rows, props.dateField))
const rangeLabel = computed(() => calendarRangeLabel(effectiveAnchor.value, mode.value))
const showTruncated = computed(() => props.total > props.rows.length)
const textFilterFields = computed(() => props.filterFields.filter(
  (field) => ['input', 'text', 'search'].includes(String(field?.type || 'input'))
))
const selectFilterFields = computed(() => props.filterFields.filter(
  (field) => !['input', 'text', 'search'].includes(String(field?.type || 'input'))
))

function eventsOf(key) {
  return eventsByDate.value.get(key) || []
}

function eventTitle(row) {
  if (props.titleField) {
    const display = row[`${props.titleField}_display`]
    if (display !== undefined && display !== null && display !== '') return String(display)
    const raw = row[props.titleField]
    if (raw !== undefined && raw !== null && raw !== '') return String(raw)
  }
  return String(row.display_name ?? row.name ?? row.code ?? row[props.rowKey] ?? '')
}

function timeOf(row) {
  const date = parseDateTime(row?.[props.dateField])
  if (!date) return ''
  return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
}

function optionsOf(field) {
  const options = field?.options || field?.filter_options || field?.enum_values || []
  return Array.isArray(options) ? options : []
}

function onFilterChange(field, value) {
  emit('filter-change', {
    key: field?.key || field?.field || '',
    value: value === null || value === undefined ? '' : value
  })
}

function onModeChange(value) {
  mode.value = value
  emit('view-change', value)
}

function shift(delta) {
  emit('anchor-change', shiftAnchor(effectiveAnchor.value, mode.value, delta))
}

function today() {
  // 周视图需要「今天所在周」，锚点必须带上日期；月视图仍用月粒度
  emit('anchor-change', mode.value === 'week' ? dateKey(new Date()) : currentAnchor())
}
</script>

<style scoped>
.meta-calendar-view {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: var(--spacing-sm);
}

.meta-calendar-view__hint {
  margin-bottom: var(--spacing-xs);
  font-size: var(--font-size-sm);
  color: var(--color-text-tertiary);
}

.meta-calendar-view__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--spacing-sm);
  flex-wrap: wrap;
  margin-bottom: var(--spacing-xs);
}

.meta-calendar-view__nav,
.meta-calendar-view__tools {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
}

.meta-calendar-view__range {
  font-size: var(--font-size-sm);
  font-weight: 600;
  color: var(--color-text-secondary);
}

.meta-calendar-view__filter {
  width: 150px;
}

.meta-calendar-view__weekdays {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  border-bottom: 1px solid var(--color-border-light, #ebeef5);
}

.meta-calendar-view__weekdays span {
  padding: var(--spacing-xs);
  text-align: center;
  font-size: 12px;
  color: var(--color-text-tertiary);
}

.meta-calendar-view__grid {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  grid-auto-rows: minmax(90px, 1fr);
  overflow-y: auto;
}

.meta-calendar-view__grid--week {
  grid-auto-rows: minmax(0, 1fr);
}

.calendar-cell {
  border-right: 1px solid var(--color-border-light, #ebeef5);
  border-bottom: 1px solid var(--color-border-light, #ebeef5);
  padding: 4px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  overflow: hidden;
}

.calendar-cell--muted {
  background: var(--color-fill-light, #fafafa);
  color: var(--color-text-tertiary);
}

.calendar-cell--today .calendar-cell__day {
  color: var(--color-primary, #409eff);
  font-weight: 700;
}

.calendar-cell__day {
  font-size: 12px;
  color: var(--color-text-secondary);
}

.calendar-cell__events {
  display: flex;
  flex-direction: column;
  gap: 2px;
  overflow-y: auto;
}

.calendar-event {
  display: flex;
  gap: 4px;
  align-items: baseline;
  width: 100%;
  padding: 2px 4px;
  border: none;
  border-radius: 3px;
  background: var(--color-primary-light-9, #ecf5ff);
  color: var(--color-primary, #409eff);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
  overflow: hidden;
}

.calendar-event__title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.calendar-event__time {
  color: var(--color-text-tertiary);
  flex: 0 0 auto;
}
</style>
