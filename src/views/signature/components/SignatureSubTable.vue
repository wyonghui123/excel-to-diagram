<template>
  <el-table
    :data="rows"
    :loading="loading"
    size="small"
    border
    stripe
    empty-text="暂无数据"
  >
    <el-table-column
      v-for="column in visibleColumns"
      :key="column.field"
      :label="column.label"
      :min-width="column.width || 110"
      show-overflow-tooltip
    >
      <template #default="{ row }">
        <el-tag
          v-if="hasOptions(column)"
          :type="optionBadgeType(column.enum_values, row[column.field], column.badge_colors)"
          size="small"
          disable-transitions
        >
          {{ optionLabel(column.enum_values, row[column.field]) }}
        </el-tag>
        <span v-else>{{ formatCell(column, row[column.field]) }}</span>
      </template>
    </el-table-column>
    <el-table-column
      v-if="previewable || signedDownloadable"
      label="操作"
      :width="signedDownloadable ? 170 : 90"
      fixed="right"
    >
      <template #default="{ row }">
        <el-button
          v-if="previewable"
          link
          type="primary"
          size="small"
          @click="emit('preview', row)"
        >
          预览
        </el-button>
        <el-button
          v-if="signedDownloadable && row.signed_available"
          link
          type="primary"
          size="small"
          @click="emit('download-signed', row)"
        >
          下载已签文件
        </el-button>
      </template>
    </el-table-column>
  </el-table>
</template>

<script setup>
/** 子表通用渲染：列头/徽标色全部来自子对象 ui-meta 的 list.columns。 */
import { computed } from 'vue'
import { formatCell, hasOptions, optionBadgeType, optionLabel } from '../columnUtils'

const props = defineProps({
  columns: { type: Array, default: () => [] },
  rows: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  previewable: { type: Boolean, default: false },
  signedDownloadable: { type: Boolean, default: false }
})

const emit = defineEmits(['preview', 'download-signed'])

const visibleColumns = computed(() =>
  (props.columns || []).filter((column) => !column.hidden_in_list))
</script>