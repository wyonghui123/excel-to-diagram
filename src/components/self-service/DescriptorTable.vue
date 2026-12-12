<template>
  <!-- [HCM P1 T14] 元数据驱动的列表表格：列完全来自后端下发的 list_columns 描述 -->
  <el-table :data="data" size="small" :empty-text="emptyText">
    <el-table-column
      v-for="column in columns"
      :key="column.field"
      :prop="column.field"
      :label="column.label"
      :width="columnWidth(column)"
    >
      <template #default="{ row }">
        <slot v-if="$slots[`cell-${column.field}`]" :name="`cell-${column.field}`" :row="row" :column="column" />
        <el-tag
          v-else-if="hasOptions(column) && enumLabel(column, cellValue(row, column))"
          :type="enumTagType(column, cellValue(row, column)) || 'info'"
          size="small"
        >
          {{ enumLabel(column, cellValue(row, column)) }}
        </el-tag>
        <span v-else>{{ formatCell(row, column) }}</span>
      </template>
    </el-table-column>
    <el-table-column
      v-for="extra in extraColumns"
      :key="extra.key"
      :label="extra.label"
      :width="extra.width"
    >
      <template #default="{ row }">
        <slot :name="`extra-${extra.key}`" :row="row" />
      </template>
    </el-table-column>
    <el-table-column
      v-if="$slots.actions && actionsVisible"
      :label="actionsLabel"
      :width="actionsWidth"
    >
      <template #default="{ row }">
        <slot name="actions" :row="row" />
      </template>
    </el-table-column>
  </el-table>
</template>

<script setup>
import {
  cellValue,
  columnWidth,
  enumLabel,
  enumTagType,
  formatCell,
  hasOptions
} from '@/utils/viewDescriptor'

defineProps({
  columns: { type: Array, default: () => [] },
  data: { type: Array, default: () => [] },
  emptyText: { type: String, default: '暂无数据' },
  // 派生列（payload 计算值，不属于任何对象字段），由调用页提供具名插槽 extra-<key>
  extraColumns: { type: Array, default: () => [] },
  actionsLabel: { type: String, default: '操作' },
  actionsWidth: { type: [String, Number], default: 110 },
  actionsVisible: { type: Boolean, default: true }
})
</script>