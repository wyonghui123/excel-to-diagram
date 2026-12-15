<!--
  MetaListTableView - MetaListPage 表格视图（列 / 排序 / 操作列 / 空态）
  [2026-12-05 前端分层] 从 MetaListPage.vue 模板 385-633 行拆出。
  父组件仍保留 `<slot name="table">`，本组件只作为其默认内容的分支之一。
  注意：cell-* 具名插槽由父组件传入，本组件继续透传给 MetaListTableCell。
-->
<template>
  <div class="table-wrapper">
    <el-table
      :ref="tableRef"
      :key="tableKey"
      v-loading="loading"
      :data="data"
      :row-key="rowKey"
      :row-class-name="options.rowClassName || undefined"
      :cell-class-name="cellClassName || undefined"
      :default-sort="defaultSort"
      :sort="sortInfo"
      border
      class="custom-table"
      table-layout="fixed"
      :height="tableHeight"
      :max-height="tableMaxHeight"
      @sort-change="handleSortChange"
      @header-dragend="onHeaderDragEnd"
      @selection-change="onTableSelectionChange"
      @row-click="handleRowClick"
      @row-dblclick="handleRowDblClick"
    >
      <el-table-column
        v-if="selectionConfig.enabled"
        type="selection"
        width="55"
        fixed="left"
      />

      <el-table-column
        v-for="column in tableColumns"
        :key="column.prop"
        :prop="column.prop"
        :label="column.label"
        :width="getColumnWidth(column)"
        :min-width="column.minWidth"
        :sortable="column.sortable ? 'custom' : false"
        :fixed="column.fixed"
        :align="column.align || 'left'"
        :header-align="column.align || 'left'"
        :show-overflow-tooltip="column.showOverflowTooltip"
        :resizable="column.resizable !== false"
      >
        <template #header>
          <MetaListTableHeader
            :column="column"
            :inline-edit-mode="inlineEditMode"
            :header-filter-values="headerFilterValues"
            :merged-form-values="mergedFormValues"
            :get-filter-width="getFilterWidth"
            :handle-header-filter="handleHeaderFilter"
            :on-header-title-click="onHeaderTitleClick"
            :get-sort-indicator-class="getSortIndicatorClass"
            :get-sort-indicator-title="getSortIndicatorTitle"
            :on-sort-indicator-click="onSortIndicatorClick"
          />
        </template>

        <template #default="{ row }">
          <MetaListTableCell
            :row="row"
            :column="column"
            :object-type="objectType"
            :object-meta="objectMeta"
            :row-key="rowKey || 'id'"
            :cell-renderers="cellRenderers"
            :inline-edit-mode="inlineEditMode"
            :inline-edit-config="inlineEditConfig"
            :is-externally-controlled="isExternallyControlled"
            :get-field-edit-config="getFieldEditConfig"
            :get-cell-value="getCellValue"
            :is-cell-editable="isCellEditable"
            :is-editing="isEditing"
            :is-hovered="isHovered"
            :set-hovered-cell="setHoveredCell"
            :clear-hovered-cell="clearHoveredCell"
            :start-edit-cell="startEditCell"
            :finish-edit-cell="finishEditCell"
            :update-draft-value="updateDraftValue"
            :is-fk-column="isFkColumn"
            :get-fk-id-value="getFkIdValue"
            :get-fk-display-value="getFkDisplayValue"
            :get-fk-target-object-type="getFkTargetObjectType"
            :get-fk-link-object-type="getFkLinkObjectType"
            :get-fk-link-id="getFkLinkId"
            :get-fk-detail-mode="getFkDetailMode"
            :is-embedded-or-dialog-mode="isEmbeddedOrDialogMode"
            :handle-fk-navigate="handleFkNavigate"
            :handle-column-link-click="handleColumnLinkClick"
            :is-business-key-column="isBusinessKeyColumn"
            :handle-business-key-click="handleBusinessKeyClick"
            :is-badge-column="isBadgeColumn"
            :get-badge-tag-type="getBadgeTagType"
            :get-badge-display-value="getBadgeDisplayValue"
            :get-cell-display-value="getCellDisplayValue"
          >
            <template v-for="(_, name) in $slots" :key="name" #[name]="slotProps">
              <slot :name="name" v-bind="slotProps || {}" />
            </template>
          </MetaListTableCell>
        </template>
      </el-table-column>

      <!-- 操作列：仅在有行级操作且非inline编辑时显示 -->
      <el-table-column
        v-if="!inlineEditConfig?.enabled && hasRowActions"
        label=""
        :width="50"
        fixed="right"
        header-align="center"
        align="center"
        class-name="action-column"
      >
        <template #default="{ row }">
          <el-dropdown
            v-if="getRowActions(row).length > 0"
            trigger="click"
            :teleported="true"
            popper-class="row-action-popper"
            @command="(key) => handleDropdownCommand(key, row)"
          >
            <el-button size="small" link class="row-action-trigger">
              <el-icon :size="16"><MoreFilled /></el-icon>
            </el-button>
            <template #dropdown>
              <el-dropdown-menu class="row-action-menu">
                <el-dropdown-item
                  v-for="action in getRowActions(row)"
                  :key="action.key"
                  :command="action.key"
                  :disabled="action.disabled"
                  :divided="action.divided"
                >
                  <el-icon :size="14">
                    <component :is="getActionIcon(action)" />
                  </el-icon>
                  {{ action.label }}
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </template>
      </el-table-column>

      <!-- [2026-10-20] 兜底详情入口列：对象无业务键列时渲染（party_relation 等薄关系
           对象全部列 business_key=false ⇒ 表格里没有任何可点进详情的列），否则不渲染、
           对有业务键列的对象零影响。复用 bk-link 样式与 handleBusinessKeyClick 既有分派。 -->
      <el-table-column
        v-if="showDetailEntryColumn"
        label=""
        :width="70"
        fixed="right"
        header-align="center"
        align="center"
        class-name="detail-entry-column"
      >
        <template #default="{ row }">
          <span
            class="bk-link bk-link--primary"
            title="查看本对象详情"
            @click.stop="handleBusinessKeyClick(row)"
          >详情</span>
        </template>
      </el-table-column>

      <!-- [MOMP 2026-08-30] 自定义空态：未选择范围时给出明确指示，替代默认"暂无数据" -->
      <template #empty>
        <div class="list-empty-state">
          <el-icon :size="32" class="list-empty-icon"><FolderOpened /></el-icon>
          <div class="list-empty-title">{{ emptyText }}</div>
          <div v-if="emptyHint" class="list-empty-hint">{{ emptyHint }}</div>
        </div>
      </template>
    </el-table>
  </div>
</template>

<script setup>
import { FolderOpened, MoreFilled } from '@element-plus/icons-vue'
import MetaListTableHeader from './MetaListTableHeader.vue'
import MetaListTableCell from './MetaListTableCell.vue'

defineOptions({ name: 'MetaListTableView' })

defineProps({
  tableRef: {},
  tableKey: {},
  loading: Boolean,
  data: { type: Array, default: () => [] },
  rowKey: String,
  /** [PII 2026-12-14] 敏感列揭示需要的对象类型 */
  objectType: { type: String, default: '' },
  /** [D14-11] 对象级元数据（含 semantics.pii.reveal_permission） */
  objectMeta: { type: Object, default: null },
  options: { type: Object, default: () => ({}) },
  // [13.10 B2 2026-12-13] 列级条件告警样式；未声明 criticality 时父组件传 undefined
  cellClassName: Function,
  defaultSort: Object,
  sortInfo: {},
  tableHeight: {},
  tableMaxHeight: {},
  handleSortChange: Function,
  onHeaderDragEnd: Function,
  onTableSelectionChange: Function,
  handleRowClick: Function,
  handleRowDblClick: Function,
  selectionConfig: { type: Object, default: () => ({}) },
  tableColumns: { type: Array, default: () => [] },
  // [N2] 单元格渲染器闸门（默认关闭，避免搜索帮助/详情子表等复用方被影响）
  cellRenderers: { type: Boolean, default: false },
  getColumnWidth: Function,
  inlineEditMode: Boolean,
  headerFilterValues: { type: Object, default: () => ({}) },
  mergedFormValues: { type: Object, default: () => ({}) },
  getFilterWidth: Function,
  handleHeaderFilter: Function,
  onHeaderTitleClick: Function,
  getSortIndicatorClass: Function,
  getSortIndicatorTitle: Function,
  onSortIndicatorClick: Function,
  getFieldEditConfig: Function,
  getCellValue: Function,
  isCellEditable: Function,
  isEditing: Function,
  isHovered: Function,
  setHoveredCell: Function,
  clearHoveredCell: Function,
  isExternallyControlled: Boolean,
  inlineEditConfig: { type: Object, default: null },
  startEditCell: Function,
  finishEditCell: Function,
  updateDraftValue: Function,
  isFkColumn: Function,
  getFkIdValue: Function,
  getFkDisplayValue: Function,
  getFkTargetObjectType: Function,
  getFkLinkObjectType: Function,
  getFkLinkId: Function,
  getFkDetailMode: Function,
  isEmbeddedOrDialogMode: Boolean,
  handleFkNavigate: Function,
  handleColumnLinkClick: Function,
  isBusinessKeyColumn: Function,
  handleBusinessKeyClick: Function,
  isBadgeColumn: Function,
  getBadgeTagType: Function,
  getBadgeDisplayValue: Function,
  getCellDisplayValue: Function,
  hasRowActions: Boolean,
  getRowActions: Function,
  handleDropdownCommand: Function,
  getActionIcon: Function,
  showDetailEntryColumn: Boolean,
  emptyText: String,
  emptyHint: String,
})
</script>

<style scoped>
.table-wrapper {
  flex: 1;
  min-height: 0;
}

.custom-table {
  height: 100%;
}

/* [13.10 B2 2026-12-13] 列级条件告警样式：只改底色/文字色，不影响取值与交互。
   未声明 criticality 的页面拿不到这些类名，样式规则保持不生效。 */
:deep(.el-table td.cell-criticality-warning) {
  background-color: var(--color-warning-bg, #fdf6ec);
  color: var(--color-warning, #b88230);
}

:deep(.el-table td.cell-criticality-danger) {
  background-color: var(--color-danger-bg, #fef0f0);
  color: var(--color-danger, #c45656);
}

:deep(.el-table td.cell-criticality-success) {
  background-color: var(--color-success-bg, #f0f9eb);
  color: var(--color-success, #529b2e);
}

:deep(.el-table td.cell-criticality-muted) {
  color: var(--color-text-secondary, #909399);
}

:deep(.el-table .el-table__header th .cell) {
  white-space: nowrap;
  overflow: visible;
}

:deep(.el-table .el-table__header th) {
  overflow: visible;
}

:deep(.action-column) {
  white-space: nowrap;
  overflow: visible;
}

:deep(.action-column .cell) {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: var(--spacing-xs);
  overflow: visible;
}

.action-buttons {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: 4px;
  flex-wrap: nowrap;
}

.row-action-trigger {
  padding: 4px !important;
  min-width: 28px !important;
  height: 28px !important;
}

.row-action-trigger:hover {
  background-color: var(--color-primary-bg) !important;
}

.row-action-menu {
  min-width: 120px;
}
.row-action-menu .el-dropdown-menu__item {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
  padding: var(--spacing-sm) var(--spacing-md);
}

.row-action-menu .el-icon {
  color: var(--color-text-secondary);
}

.row-action-menu .el-dropdown-menu__item:not(.is-disabled):hover .el-icon {
  color: var(--color-primary);
}

/* 行操作下拉弹层：使用 :deep() 因为 popper 是 teleport=false 后渲染在组件内 */
:deep(.row-action-popper) {
  z-index: var(--z-index-select) !important;
}

/* 不可编辑单元格在编辑模式下的样式 */
:deep(.el-table--inline-edit-mode) .cell-is-immutable {
  background-color: #f5f7fa !important;
  color: #909399;
}

:deep(.el-table--inline-edit-mode) .cell-is-immutable:hover {
  background-color: #ebeef5 !important;
}

.bk-link {
  /* 业务键链接：与原版一致使用黑色文本，hover 用 primary 强调 */
  color: var(--color-text-primary);
  cursor: pointer;
  transition: color 0.15s ease, text-decoration 0.15s ease;
}

.bk-link:hover {
  color: var(--color-primary);
  text-decoration: underline;
}

/* [FIX 2026-06-16] 业务键(主key) 高亮：YonDesign primary 橙色，font-weight 500 */
.bk-link--primary {
  color: var(--color-primary);
  font-weight: 500;
}

.bk-link--primary:hover {
  color: var(--color-primary-hover);
  text-decoration: underline;
}

.bk-empty {
  color: var(--color-text-tertiary);
}
</style>