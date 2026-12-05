<!--
  MetaListTableHeader - MetaListPage 表格列头（排序 / 锁定图标 / 筛选器）
  [2026-12-05 前端分层] 从 MetaListPage.vue 模板 426-477 行拆出。
-->
<template>
  <div class="column-header" :class="{ 'is-immutable': column.immutable && inlineEditMode, 'is-sortable': column.sortable }">
    <el-tooltip
      :content="column.label + (column.immutable && inlineEditMode ? ' (不可编辑)' : '')"
      placement="top"
      :show-after="300"
      effect="dark"
      :teleported="false"
      popper-class="app-tooltip-popper"
    >
      <span
        class="column-title"
        :class="{ 'is-sortable': column.sortable }"
        :title="column.sortable ? '点击列名排序' : ''"
        @click.stop="onHeaderTitleClick(column)"
      >
        {{ column.label }}
        <el-icon v-if="column.immutable && inlineEditMode" class="immutable-icon">
          <Lock />
        </el-icon>
      </span>
    </el-tooltip>
    <!-- [FIX 2026-06-10] 自定义列头补回排序指示器：Element Plus 自定义 header
     插槽后内置 sort icon 丢失 -->
    <span
      v-if="column.sortable"
      class="sort-indicator"
      :class="getSortIndicatorClass(column)"
      :title="getSortIndicatorTitle(column)"
      @click.stop="onSortIndicatorClick(column)"
    >
      <el-icon class="sort-icon sort-icon--asc">
        <CaretTop />
      </el-icon>
      <el-icon class="sort-icon sort-icon--desc">
        <CaretBottom />
      </el-icon>
    </span>
    <TableHeaderFilter
      v-if="column.filterable"
      :filter-type="column.filter_type || 'search'"
      :options="column.filter_options || column.options || []"
      :enum-type="column.enum_type || ''"
      :placeholder="column.filter_placeholder || '输入搜索'"
      :model-value="headerFilterValues[column.prop]"
      :width="getFilterWidth(column)"
      :value-help-config="column.valueHelpConfig || column.value_help || null"
      :form-values="mergedFormValues"
      @update:model-value="(val) => handleHeaderFilter(column.prop, val)"
    />
  </div>
</template>

<script setup>
import { CaretBottom, CaretTop, Lock } from '@element-plus/icons-vue'
import TableHeaderFilter from '@/components/business/TableHeaderFilter/TableHeaderFilter.vue'

defineOptions({ name: 'MetaListTableHeader' })

defineProps({
  column: { type: Object, required: true },
  inlineEditMode: Boolean,
  headerFilterValues: { type: Object, default: () => ({}) },
  mergedFormValues: { type: Object, default: () => ({}) },
  getFilterWidth: Function,
  handleHeaderFilter: Function,
  onHeaderTitleClick: Function,
  getSortIndicatorClass: Function,
  getSortIndicatorTitle: Function,
  onSortIndicatorClick: Function,
})
</script>

<style scoped>
.column-header {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
}

.column-header.is-immutable .column-title {
  color: #909399;
}

.column-title {
  display: flex;
  align-items: center;
  gap: 4px;
}

/* [FIX 2026-06-10] 可排序列名加 cursor 提示 + 颜色变化 */
.column-title.is-sortable {
  cursor: pointer;
  user-select: none;
  transition: color 0.15s ease;
}
.column-title.is-sortable:hover {
  color: var(--color-primary);
}

/* [FIX 2026-06-10] 排序指示器: 双箭头三态 */
/* [UX 2026-06-21] 默认隐藏，hover 列头时显示，激活态常驻 */
.sort-indicator {
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  margin-left: 2px;
  cursor: pointer;
  user-select: none;
  line-height: 1;
  gap: 0;
  flex-shrink: 0;
  opacity: 0;
  transition: opacity 0.15s ease, color 0.15s ease;
}
/* hover 列头时显示排序图标 */
.column-header:hover .sort-indicator {
  opacity: 1;
}
/* hover 列头时显示过滤图标 (子组件 TableHeaderFilter) */
.column-header:hover :deep(.filter-trigger) {
  opacity: 0.6;
}
/* 过滤激活态：常驻显示，不受 hover 影响 */
.column-header :deep(.filter-trigger.is-active) {
  opacity: 1;
}
/* hover 图标本身：全显 + 背景 */
.column-header :deep(.filter-trigger:hover) {
  opacity: 1;
  background-color: rgba(64, 158, 255, 0.15);
}
/* 排序激活态：常驻显示，不受 hover 影响 */
.sort-indicator.is-asc,
.sort-indicator.is-desc {
  opacity: 1;
}
.sort-indicator .sort-icon {
  font-size: 11px;
  height: 7px;
  width: 11px;
  color: #c0c4cc;
  transition: color 0.15s ease;
}
.sort-indicator:hover .sort-icon {
  color: var(--color-primary);
}
.sort-indicator.is-asc .sort-icon--asc {
  color: var(--color-primary);
}
.sort-indicator.is-desc .sort-icon--desc {
  color: var(--color-primary);
}
.sort-indicator.is-asc .sort-icon--desc,
.sort-indicator.is-desc .sort-icon--asc {
  color: #e4e7ed;
}

.immutable-icon {
  color: #c0c4cc;
  font-size: 12px;
}
</style>