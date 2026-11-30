<template>
  <div class="analytics-table__wrapper">
    <table class="analytics-table">
      <thead>
        <tr>
          <th v-for="column in columns" :key="column.id" scope="col">
            {{ column.display_name || column.id }}
          </th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="(row, rowIndex) in rows"
          :key="rowIndex"
          :class="['analytics-table__row', `analytics-table__row--${row.__type || 'detail'}`]"
        >
          <td
            v-for="(column, columnIndex) in columns"
            :key="column.id"
            :class="{ 'analytics-table__cell--drillable': isDrillable(row, column) }"
            @click="handleCellClick(row, column)"
          >
            <span
              v-if="columnIndex === 0 && row.__type === 'subtotal'"
              class="analytics-table__subtotal-tag"
            >小计</span>
            <span :style="columnIndex === 0 ? indentStyle(row) : null">
              {{ displayValue(row, column) }}
            </span>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  /** 含 __type（detail|subtotal）与 __level 的行 */
  rows: { type: Array, default: () => [] },
  /** [{ id, display_name }] */
  dimensions: { type: Array, default: () => [] },
  /** [{ id, display_name, format }] */
  measures: { type: Array, default: () => [] },
})

const emit = defineEmits(['cell-click'])

const columns = computed(() => [
  ...props.dimensions.map((d) => ({ ...d, measure: false })),
  ...props.measures.map((m) => ({ ...m, measure: true })),
])

function isDrillable(row, column) {
  if (!row || row.__type !== 'detail') return false
  if (!column || column.measure) return false
  const value = row[column.id]
  return value !== null && value !== undefined && value !== ''
}

function handleCellClick(row, column) {
  if (!isDrillable(row, column)) return
  emit('cell-click', { row, dimension: column })
}

function indentStyle(row) {
  const level = Math.max((row?.__level || 1) - 1, 0)
  return { paddingLeft: `${level * 16}px` }
}

function displayValue(row, column) {
  const value = row?.[column.id]
  if (value === null || value === undefined || value === '') return '—'
  return value
}
</script>

<style scoped>
.analytics-table__wrapper {
  overflow: auto;
}

.analytics-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.analytics-table th,
.analytics-table td {
  padding: 8px 12px;
  border-bottom: 1px solid var(--color-border-secondary, #f0f0f0);
  text-align: left;
  white-space: nowrap;
}

.analytics-table th {
  background: var(--color-bg-secondary, #fafafa);
  font-weight: 600;
  color: var(--color-text-primary, #111827);
}

.analytics-table td {
  color: var(--color-text-primary, #111827);
  font-variant-numeric: tabular-nums;
}

.analytics-table__row--subtotal td {
  background: var(--color-bg-secondary, #fafafa);
  font-weight: 600;
}

.analytics-table__subtotal-tag {
  display: inline-block;
  margin-right: 6px;
  padding: 0 6px;
  font-size: 11px;
  font-weight: 500;
  color: var(--color-primary, #2563eb);
  border: 1px solid currentColor;
  border-radius: 4px;
  line-height: 16px;
}

.analytics-table__cell--drillable {
  cursor: pointer;
  color: var(--color-primary, #2563eb);
}

.analytics-table__cell--drillable:hover {
  text-decoration: underline;
}
</style>