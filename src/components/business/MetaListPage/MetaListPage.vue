<template>
  <div class="meta-list-page" :class="{ 'meta-list-page--compact': displayMode !== 'page' }">
    <NavigationSourceInfo
      v-if="isNavTarget && navSourceInfo"
      :source-type="navSourceInfo.sourceType"
      :source-ids="navSourceInfo.sourceIds"
      :source-names="navSourceInfo.sourceNames"
      :association-name="navSourceInfo.associationName"
      :association-label="navSourceInfo.associationLabel"
      @navigate-back="onNavigateBack"
    />

    <!-- [2026-12-05 前端分层] 4 个具名插槽保留在父组件，默认内容替换为子组件；
         外部通过 #toolbar/#table/#pagination/#dialogs 覆盖的语义完全不变。 -->
    <slot name="toolbar">
      <MetaListToolbar
        :hide-toolbar="hideToolbar"
        :is-page-mode="isPageMode"
        :search-fields="searchFields"
        v-model:keyword="keyword"
        :search-placeholder="searchPlaceholder"
        :primary-toolbar-actions="primaryToolbarActions"
        :secondary-toolbar-actions="secondaryToolbarActions"
        :get-filtered-toolbar-actions="getFilteredToolbarActions"
        :on-keyword-search="onKeywordSearch"
        :on-reset-filters="onResetFilters"
        :on-toolbar-action="onToolbarAction"
        :visible-batch-actions="visibleBatchActions"
        :total-selected-count="totalSelectedCount"
        :clear-all-selection="clearAllSelection"
        :on-batch-action="onBatchAction"
        :navigable-associations="navigableAssociations"
        :selected-ids="selectedIds"
        :loading="loading"
        :hide-association-navigation="hideAssociationNavigation"
        :on-association-navigate="onAssociationNavigate"
        :is-preferences-enabled="isPreferencesEnabled"
        :ordered-columns="orderedColumns"
        :is-column-hidden="isColumnHidden"
        :preferred-columns="preferredColumns"
        :toggle-column-hidden="toggleColumnHidden"
        :move-column="moveColumn"
        :reset-column-preferences="resetColumnPreferences"
        :inline-edit-config="inlineEditConfig"
        :inline-edit-mode="inlineEditMode"
        :is-externally-controlled="isExternallyControlled"
        :enable-inline-edit="enableInlineEdit"
        :disable-inline-edit="disableInlineEdit"
        :hidden-filter-fields="hiddenFilterFields"
        :view-preset-names="viewPresetNames"
        :role-views="roleViews"
        :current-view-name="viewName"
        @apply-role-view="applyRoleView"
        @save-view-preset="saveViewPreset"
        @apply-view-preset="applyViewPreset"
        @delete-view-preset="deleteViewPreset"
        v-model:advanced-filter-visible="advancedFilterVisible"
      />
      <MetaListAdvancedFilter
        :visible="advancedFilterVisible && hiddenFilterFields.length > 0 && !hideToolbar"
        :fields="hiddenFilterFields"
        :filter-values="filterValues"
        :handle-filter-change="handleFilterChange"
        :is-date-range-type="isDateRangeType"
        :is-number-range-type="isNumberRangeType"
        :dynamic-options="dynamicFilterOptions"
        :on-keyword-search="onKeywordSearch"
        :reset-advanced-filters="resetAdvancedFilters"
      />
    </slot>

    <!-- [B2 §5.3 ②③ 2026-12-14] Display As：仅 views.enabled.length 大于 1 时出现 -->
    <MetaListViewSwitcher
      v-if="listViewShowSwitcher"
      :modes="listViewModes"
      :model-value="listViewMode"
      @update:model-value="setListViewMode"
    />

    <slot name="table">
      <MetaBoardView
        v-if="isBoardView"
        :object-type="objectType"
        :columns="boardColumns"
        :rows="data"
        :card-fields="boardCardFields"
        :group-field="boardGroupField"
        :move="boardMove"
        :collapsed="boardCollapsed"
        :row-key="rowKey"
        :title-field="boardTitleField"
        :loading="loading"
        :total="pagination.total"
        @card-click="handleBusinessKeyClick"
      />
      <MetaCalendarView
        v-else-if="isCalendarView"
        :rows="data"
        :date-field="calendarDateField"
        :end-field="calendarEndField"
        :title-field="calendarTitleField"
        :default-view="calendarDefaultView"
        :anchor="calendarAnchor"
        :filter-fields="calendarFilterFields"
        :filters="filterValues"
        :row-key="rowKey"
        :loading="loading"
        :total="pagination.total"
        @event-click="handleBusinessKeyClick"
        @anchor-change="setCalendarAnchor"
        @filter-change="onCalendarFilterChange"
      />
      <div v-else class="table-section">
        <MetaListCardView
          v-if="useCardView"
          :loading="loading"
          :data="data"
          :empty-text="emptyText"
          :empty-hint="emptyHint"
          :row-key="rowKey"
          :selection-config="selectionConfig"
          :is-card-selected="isCardSelected"
          :toggle-card-selection="toggleCardSelection"
          :card-title-opens-detail="cardTitleOpensDetail"
          :handle-business-key-click="handleBusinessKeyClick"
          :inline-edit-config="inlineEditConfig"
          :has-row-actions="hasRowActions"
          :get-row-actions="getRowActions"
          :handle-dropdown-command="handleDropdownCommand"
          :get-action-icon="getActionIcon"
          :card-columns="cardColumns"
          :card-primary="cardPrimary"
          :get-cell-display-value="getCellDisplayValue"
          :is-fk-column="isFkColumn"
          :get-fk-id-value="getFkIdValue"
          :get-fk-display-value="getFkDisplayValue"
          :get-fk-target-object-type="getFkTargetObjectType"
          :get-fk-link-object-type="getFkLinkObjectType"
          :get-fk-link-id="getFkLinkId"
          :get-fk-detail-mode="getFkDetailMode"
          :is-embedded-or-dialog-mode="isEmbeddedOrDialogMode"
          :handle-fk-navigate="handleFkNavigate"
          :is-badge-column="isBadgeColumn"
          :get-badge-tag-type="getBadgeTagType"
          :get-badge-display-value="getBadgeDisplayValue"
        >
          <!-- 透传 cell-* 等插槽，保证祖父级自定义单元格渲染不丢失 -->
          <template v-for="(_, name) in $slots" :key="name" #[name]="slotProps">
            <slot :name="name" v-bind="slotProps || {}" />
          </template>
        </MetaListCardView>
        <MetaListTableView
    :cell-renderers="cellRenderers"
          v-else
          :table-ref="tableRef"
          :table-key="tableKey"
          :loading="loading"
          :data="data"
          :row-key="rowKey"
          :object-type="objectType"
          :object-meta="metaConfig"
          :options="options"
          :default-sort="defaultSort"
          :sort-info="sortInfo"
          :table-height="tableHeight"
          :table-max-height="tableMaxHeight"
          :handle-sort-change="handleSortChange"
          :on-header-drag-end="onHeaderDragEnd"
          :on-table-selection-change="onTableSelectionChange"
          :handle-row-click="handleRowClick"
          :handle-row-dbl-click="handleRowDblClick"
          :selection-config="selectionConfig"
          :table-columns="tableColumns"
          :cell-class-name="hasCriticality ? cellClassName : undefined"
          :get-column-width="getColumnWidth"
          :inline-edit-mode="inlineEditMode"
          :header-filter-values="headerFilterValues"
          :merged-form-values="mergedFormValues"
          :get-filter-width="getFilterWidth"
          :handle-header-filter="handleHeaderFilter"
          :on-header-title-click="onHeaderTitleClick"
          :get-sort-indicator-class="getSortIndicatorClass"
          :get-sort-indicator-title="getSortIndicatorTitle"
          :on-sort-indicator-click="onSortIndicatorClick"
          :get-field-edit-config="getFieldEditConfig"
          :get-cell-value="getCellValue"
          :is-cell-editable="isCellEditable"
          :is-editing="isEditing"
          :is-hovered="isHovered"
          :set-hovered-cell="setHoveredCell"
          :clear-hovered-cell="clearHoveredCell"
          :is-externally-controlled="isExternallyControlled"
          :inline-edit-config="inlineEditConfig"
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
          :has-row-actions="hasRowActions"
          :get-row-actions="getRowActions"
          :handle-dropdown-command="handleDropdownCommand"
          :get-action-icon="getActionIcon"
          :show-detail-entry-column="showDetailEntryColumn"
          :empty-text="emptyText"
          :empty-hint="emptyHint"
        >
          <!-- 透传 cell-* 等插槽，保证祖父级自定义单元格渲染不丢失 -->
          <template v-for="(_, name) in $slots" :key="name" #[name]="slotProps">
            <slot :name="name" v-bind="slotProps || {}" />
          </template>
        </MetaListTableView>
      </div>
    </slot>

    <!-- Inline Edit 工具栏 -->
    <InlineEditToolbar
      v-if="inlineEditConfig?.enabled && !isExternallyControlled"
      :show="hasUnsavedChanges"
      :draft-count="draftValues.size"
      :position="inlineEditConfig?.toolbarPosition || 'bottom'"
      :saving="loading"
      @save="saveDraftValues"
      @cancel="cancelInlineEdit"
    />

    <slot name="pagination">
      <MetaListPagination
        v-if="isTableView"
        :show-pagination="showPagination"
        :pagination="pagination"
        :pagination-config="paginationConfig"
        :effective-pagination-layout="effectivePaginationLayout"
        :effective-pager-count="effectivePagerCount"
        :handle-page-size-change="handlePageSizeChange"
        :handle-page-change="handlePageChange"
      />
    </slot>

    <slot name="dialogs">
    </slot>

    <!-- 内置弹层：与拆分前一致，作为 #dialogs 插槽的兄弟节点，覆盖 #dialogs 不影响内置弹层 -->
    <MetaListDialogs
      v-model:show-export-dialog="showExportDialog"
      v-model:show-import-dialog="showImportDialog"
      v-model:show-detail-drawer="showDetailDrawer"
      v-model:selected-detail-id="selectedDetailId"
      v-model:show-delete-confirm="showDeleteConfirm"
      :object-type="objectType"
      :meta-config="metaConfig"
      :data-length="data.length"
      :filtered-total-count="filteredTotalCount"
      :export-filters="exportFilters"
      :sort-info="sortInfo"
      :default-sort="defaultSort"
      :handle-export-success="handleExportSuccess"
      :visible-columns="visibleColumns"
      :import-options="importOptions"
      :import-context="importContext"
      :handle-import-success="handleImportSuccess"
      :enable-detail-page="enableDetailPage"
      :detail-create-mode="detailCreateMode"
      :detail-title="detailTitle"
      :detail-edit-mode="detailEditMode"
      :create-initial-values="createInitialValues"
      :enable-auto-delete="enableAutoDelete"
      :handle-detail-delete="handleDetailDelete"
      :handle-detail-close="handleDetailClose"
      :handle-detail-created="handleDetailCreated"
      :handle-detail-saved="handleDetailSaved"
      :delete-confirm-title="deleteConfirmTitle"
      :delete-confirm-message="deleteConfirmMessage"
      :delete-loading="deleteLoading"
      :execute-delete="executeDelete"
    />
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useListActionStore } from '@/stores/listActionStore'
import InlineEditToolbar from './InlineEditToolbar.vue'
import NavigationSourceInfo from './NavigationSourceInfo.vue'
import { useMetaListPage } from './useMetaListPage'
// [2026-12-05 前端分层] 巨型模板拆出的子组件（父组件保留 4 个具名插槽的覆盖语义）
import MetaListToolbar from './MetaListToolbar.vue'
import MetaListAdvancedFilter from './MetaListAdvancedFilter.vue'
import MetaListCardView from './MetaListCardView.vue'
import MetaListTableView from './MetaListTableView.vue'
import MetaListPagination from './MetaListPagination.vue'
import MetaListDialogs from './MetaListDialogs.vue'
// [13.10 B4 2026-12-13] 动态筛选项：面板首次展开时懒加载（未声明 options_source 的字段零影响）
import { useDynamicFilterOptions } from './useDynamicFilterOptions'
// [B2 §5.3 ②③ 2026-12-14] 列表呈现层：Display As + 看板 / 日历（仅声明 views 时挂载）
import MetaListViewSwitcher from './MetaListViewSwitcher.vue'
import MetaBoardView from './MetaBoardView.vue'
import MetaCalendarView from './MetaCalendarView.vue'
import { useListViewMode } from '@/composables/useListViewMode'
import { resolveBoardColumns, resolveCardFields } from '@/services/meta/listViewService'

// [FR-004] 声明组件名以支持 keep-alive include 白名单匹配
defineOptions({ name: 'MetaListPage' })

const props = defineProps({
  // [N2] 单元格渲染器闸门：默认关闭，仅 object_list / worklist 等元数据列表壳显式开启
  cellRenderers: { type: Boolean, default: false },
  objectType: {
    type: String,
    required: true
  },
  // [M0 2026-11-16] YAML variants 视图名；空 = 基础视图（行为不变）
  viewName: {
    type: String,
    default: ''
  },
  options: {
    type: Object,
    default: () => ({})
  },
  initialFilters: {
    type: Object,
    default: () => ({})
  },
  importOptions: {
    type: Object,
    default: () => ({ validateBeforeImport: true })
  },
  rowActionsWidth: {
    type: [Number, String],
    default: 200
  },
  enableDetail: {
    type: Boolean,
    default: true
  },
  enableAutoCrud: {
    type: Boolean,
    default: true
  },
  rowMutability: {
    type: String,
    default: null,
    validator: (v) => [null, 'locked', 'extensible', 'fullEditable'].includes(v)
  },
  externalEditing: {
    type: Boolean,
    default: null
  },
  // [MOMP 2026-08-30] 空态文案（用于"未选择范围"等场景给出明确指示，替代默认"暂无数据"）
  emptyText: {
    type: String,
    default: '暂无数据'
  },
  emptyHint: {
    type: String,
    default: ''
  },
  // ========== compact mode props ==========
  displayMode: {
    type: String,
    default: 'page',
    validator: (v) => ['page', 'embedded', 'dialog'].includes(v)
  },
  hideToolbar: {
    type: Boolean,
    default: false
  },
  columnsOverride: {
    type: Array,
    default: null
  },
  // [2026-12-13] 纯 UI 追加列（如「行内操作」列）：只追加在元数据列之后，
  //   不参与列序个性化/隐藏，也不进入移动端列降级的分级集合；
  //   单元格由复用方通过 `#cell-<prop>` 插槽完全接管。
  extraColumns: {
    type: Array,
    default: () => []
  },
  // [FIX 2026-06-14] 排除的列 key 列表（page 模式生效，传入后从 meta columns 过滤掉指定 key）
  // 适用场景: 子对象页的 children 列表 (如 product → version) 隐藏冗余的父对象列
  excludeColumnKeys: {
    type: Array,
    default: () => []
  },
  excludeIds: {
    type: Array,
    default: () => []
  },
  rowKey: {
    type: String,
    default: 'id'
  },
  rowActionsOverride: {
    type: Array,
    default: null
  },
  extraRowActions: {
    type: Array,
    default: null
  },
  toolbarActionsOverride: {
    type: Array,
    default: null
  },
  batchActionsOverride: {
    type: Array,
    default: null
  },
  extraBatchActions: {
    type: Array,
    default: () => []
  },
  hideAssociationNavigation: {
    type: Boolean,
    default: true
  }
})

const emit = defineEmits([
  'action',
  'create',
  'edit',
  'delete',
  'detail',
  'export',
  'import',
  'batch-delete',
  'batch-action',
  'data-loaded',
  'request-edit',
  'toolbar-action',
  'selection-change',
  'row-click',
  'row-dblclick'
])

const {
  metaConfig,
  columns,
  visibleColumns,
  data,
  loading,
  selectedRows,
  selectedIds,
  totalSelectedCount,
  filterFields,
  visibleFilterFields,
  filterValues,
  headerFilterValues,
  contextFilters,
  setContextFilters,
  searchFields,
  keyword,
  toolbarActions,
  rowActions,
  batchActions,
  pagination,
  paginationConfig,
  sortInfo,
  defaultSort,
  filteredTotalCount,
  selectionConfig,
  exportFilters,
  init,
  loadList,
  refresh,
  handleAction,
  handleToolbarAction,
  handleBatchAction,
  handleSortChange,
  handlePageChange,
  handlePageSizeChange,
  handleSelectionChange,
  handleHeaderFilter,
  resetFilters,
  handleFilter,
  getRowActions,
  clearAllSelection,
  showExportDialog,
  showImportDialog,
  handleExportSuccess,
  handleImportSuccess,
  handleBatchExport,
  handleBatchImport,
  inlineEditConfig,
  inlineEditMode,
  draftValues,
  editingCell,
  hoveredCell,
  hasUnsavedChanges,
  enableInlineEdit,
  disableInlineEdit,
  startEditCell,
  finishEditCell,
  updateDraftValue,
  addNewRow,
  removeNewRow,
  cancelInlineEdit,
  saveDraftValues,
  getDraftCreates,
  isCellEditable,
  getFieldEditConfig,
  getCellValue,
  isEditing,
  isHovered,
  setHoveredCell,
  clearHoveredCell,
  navigableAssociations,
  getNavigableAssociations,
  batchGetAssociationCounts,
  tableRef,
  coordinator,
  sortClickCycle,
  listPreferences,
  isPreferencesEnabled,
  orderedColumns,
  preferredColumns,
  hiddenColumnSet,
  visibleBatchActions,
  onTableSelectionChange,
  navigationSource,
  parseNavigationParams,
  navigateToAssociation,
  navigateBack,
  isNavigationTarget,
  getNavigationFilterParam,
  isNavTarget,
  navSourceInfo,
  onAssociationNavigate,
  onNavigateBack,
  hasDetailConfig,
  enableDetailPage,
  hasBusinessKeyColumn,
  showDetailEntryColumn,
  cardTitleOpensDetail,
  importContext,
  mergedFormValues,
  enableAutoDelete,
  hasRowActions,
  primaryToolbarActions,
  secondaryToolbarActions,
  showDetailDrawer,
  currentDetailRow,
  selectedDetailId,
  detailEditMode,
  detailCreateMode,
  tableKey,
  createInitialValues,
  forceRefresh,
  detailTitle,
  showDeleteConfirm,
  deleteConfirmTitle,
  deleteConfirmMessage,
  deleteLoading,
  deleteTargetRow,
  computedActionWidth,
  getColumnWidth,
  onHeaderDragEnd,
  isColumnHidden,
  toggleColumnHidden,
  moveColumn,
  resetColumnPreferences,
  isExternallyControlled,
  isPageMode,
  isEmbeddedOrDialogMode,
  tableHeight,
  tableMaxHeight,
  isCompactMode,
  getIconComponent,
  getActionIcon,
  isMobile,
  searchPlaceholder,
  tableColumns,
  hasCriticality,
  cellClassName,
  useCardView,
  effectivePaginationLayout,
  effectivePagerCount,
  showPagination,
  cardPrimaryColumn,
  cardColumns,
  cardPrimary,
  isCardSelected,
  toggleCardSelection,
  getCellDisplayValue,
  isFkColumn,
  getFkTargetObjectType,
  getFkLinkObjectType,
  getFkLinkId,
  getFkIdValue,
  getFkDetailMode,
  isTargetInSamePage,
  getFkDisplayValue,
  isBusinessKeyColumn,
  columnEnumOptions,
  getColumnEnumValues,
  loadColumnEnums,
  isBadgeColumn,
  getBadgeTagType,
  getBadgeDisplayValue,
  isDateRangeType,
  isNumberRangeType,
  getFilterWidth,
  handleRowClick,
  handleRowDblClick,
  getSortIndicatorClass,
  getSortIndicatorTitle,
  onSortIndicatorClick,
  onHeaderTitleClick,
  advancedFilterVisible,
  hiddenFilterFields,
  handleFilterChange,
  resetAdvancedFilters,
  onKeywordSearch,
  onResetFilters,
  canPerformCrud,
  canDelete,
  getFilteredToolbarActions,
  onToolbarAction,
  onBatchAction,
  handleDropdownCommand,
  onRowAction,
  hasDetailPageRoute,
  navigateToDetailPage,
  navigateToDetailPageForCreate,
  navigateToPage,
  hasCustomDialog,
  openCreateDrawer,
  openDetailDrawer,
  handleColumnLinkClick,
  handleBusinessKeyClick,
  handleFkNavigate,
  handleDetailClose,
  handleDetailCreated,
  handleDetailSaved,
  handleDetailDelete,
  openDeleteConfirm,
  executeDelete,
  viewPresetNames,
  saveViewPreset,
  applyViewPreset,
  deleteViewPreset,
  // [N3c-2 2026-12-14] 角色视图：viewName 为当前视图名（随切换更新），roleViews 来自 meta.variant_access
  viewName,
  roleViews,
  applyRoleView
} = useMetaListPage(props, emit, { useListActionStore })

// [B2 §5.3 ②③ 2026-12-14] 视图模式状态（未声明 views ⇒ hasViews=false，走原表格分支）
const {
  views: listViews,
  hasViews: hasListViews,
  currentView: listViewMode,
  anchor: calendarAnchor,
  setView: setListViewMode,
  setAnchor: setCalendarAnchor
} = useListViewMode({ metaConfig, urlSync: isPageMode.value })

const listViewModes = computed(() => listViews.value.enabled)
const listViewShowSwitcher = computed(() => hasListViews.value)
const isTableView = computed(() => !hasListViews.value || listViewMode.value === 'table')
const isBoardView = computed(
  () => hasListViews.value && listViewMode.value === 'board' && !!listViews.value.board
)
const isCalendarView = computed(
  () => hasListViews.value && listViewMode.value === 'calendar' && !!listViews.value.calendar
)

// 看板：列顺序取枚举声明（column_order 仅覆盖），卡片字段引用既有列
const boardGroupField = computed(() => listViews.value.board?.group_field || '')
const boardCollapsed = computed(() => listViews.value.board?.collapsed_columns || [])
const boardMove = computed(() => listViews.value.board?.move || null)
const boardTitleField = computed(() => (
  listViews.value.board?.title_field || metaConfig.value?.display_name_field || ''
))
const boardColumns = computed(() => resolveBoardColumns(
  columns.value,
  boardGroupField.value,
  listViews.value.board?.column_order || []
))
const boardCardFields = computed(() => resolveCardFields(
  columns.value, listViews.value.board?.card_fields || []
))

// 日历：日期字段与筛选一律引用既有列/筛选声明
const calendarDateField = computed(() => listViews.value.calendar?.date_field || '')
const calendarEndField = computed(() => listViews.value.calendar?.end_field || '')
const calendarTitleField = computed(() => (
  listViews.value.calendar?.title_field || metaConfig.value?.display_name_field || ''
))
const calendarDefaultView = computed(() => listViews.value.calendar?.default_view || 'month')
const calendarFilterFields = computed(() => {
  const keys = listViews.value.calendar?.filter_fields || []
  if (!keys.length) return []
  return keys.map((key) => {
    const column = (columns.value || []).find(
      (item) => (item.prop || item.key) === key)
    return {
      key,
      title: column?.label || key,
      type: column?.filter_type || 'input',
      options: column?.filter_options || column?.enum_values || []
    }
  })
})

function onCalendarFilterChange({ key, value }) {
  if (!key) return
  handleFilterChange(key, value === '' ? undefined : value)
  onKeywordSearch()
}

// [13.10 B4 2026-12-13] 动态筛选项：仅声明了 options_source 的字段在展开时拉取，
//   失败回退静态 options；缓存 TTL 由声明决定（缺省 5min），并发请求去重。
const { dynamicOptions: dynamicFilterOptions } = useDynamicFilterOptions({
  fields: hiddenFilterFields,
  active: advancedFilterVisible
})
defineExpose({
  tableRef,
  // [FIX 2026-06-29] 暴露 onRowAction 让 MOMP/GenericObjectList 等父组件可在 dblclick 时触发 action
  onRowAction,
  metaConfig,
  data,
  loading,
  selectedRows,
  selectedIds,
  totalSelectedCount,
  pagination,
  sortInfo,
  defaultSort,
  filteredTotalCount,
  keyword,
  refresh: forceRefresh,
  loadList,
  resetFilters,
  /**
   * [FIX 2026-06-14] 外部设置搜索关键词 (避免 ref 通过 defineExpose 被自动 unwrap 后无法赋值)
   * AssignmentDialog 等 dialog 模式下需要外部搜索框联动 MetaListPage 内部 keyword
   */
  setKeyword(value) {
    keyword.value = value ?? ''
  },
  setContextFilters,
  clearAllSelection,
  showExportDialog,
  showImportDialog,
  showDetailDrawer,
  selectedDetailId,
  openDetailDrawer,
  navigableAssociations,
  isNavTarget,
  navigationSource,
  inlineEditMode,
  hasUnsavedChanges,
  draftValues,
  saveDraftValues,
  cancelInlineEdit,
  enableInlineEdit,
  disableInlineEdit,
  isExternallyControlled,
  addNewRow,
  getDraftCreates
})
</script>

<style scoped>
/* [FIX 2026-06-11] Unify meta-list-page as one rounded card so toolbar and table
   read as a single component instead of toolbar floating above the table.
   - .meta-list-page now owns the background + border-radius (was missing)
   - .toolbar drops its own background + border-radius and gains a divider line
   - Layout fixes from 2026-06-09 (overflow-x, min-height, position: relative,
     flex-wrap: nowrap) are preserved to keep the historical drift regression
     from recurring (see docs/lessons-learned/layout/toolbar-drift-recurrence.md). */
.meta-list-page {
  display: flex;
  flex-direction: column;
  /* [FIX 2026-06-20] 用 flex:1 + min-height:0 替代 height:100%
     在 flex 容器中 height:100% 不可靠, flex:1 让元素填满剩余空间 */
  flex: 1;
  min-height: 0;
  flex-shrink: 1;
  gap: 0;
  overflow: hidden;
  background: var(--color-bg-container);
  border-radius: var(--border-radius-md);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04);
}

/* ==========================================================================
   [2026-10-12 移动端适配] ≤768px
   注意：.meta-list-page 的 overflow:hidden 与 .toolbar 的 flex-wrap:nowrap
   是2026-06-09 为修PC 端工具栏漂移回归刻意保留的
   (docs/lessons-learned/layout/toolbar-drift-recurrence.md)，
   故本段只在窄屏断点内覆盖，不动 PC 行为。
   问题：窄屏下 overflow:hidden 让宽表格被直接裁掉，数据不可见；
         工具栏 nowrap 使按钮只能横滑，出货率低。
   [2026-12-05 前端分层] 工具栏/分页器自身的窄屏规则随子组件迁到各自 scoped 样式。
   ========================================================================== */
@media screen and (max-width: 768px) {
  .meta-list-page {
    /* 表格需要横向滚动才能读，裁切比滚动更糟 */
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
  }
}

.table-section {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  min-height: 0;
}

/* [MOMP 2026-08-30] 空态提示：未选择范围时给出明确指示
   [2026-12-05 前端分层] 卡片视图与表格视图共用同一份空态样式，渲染在子组件内，
   故在父级用 :deep() 单份保留，避免两份定义漂移。 */
:deep(.list-empty-state) {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 32px 16px;
  gap: 8px;
  color: var(--color-text-tertiary);
}

:deep(.list-empty-state .list-empty-icon) {
  color: var(--color-text-quaternary, #c0c4cc);
}

:deep(.list-empty-state .list-empty-title) {
  font-size: var(--font-size-sm);
  color: var(--color-text-secondary);
}

:deep(.list-empty-state .list-empty-hint) {
  font-size: var(--font-size-sm);
  color: var(--color-text-tertiary);
}

/* ==========================================================================
   [compact mode] embedded/dialog 模式：去掉外层卡片观感。
   Embedded/dialog use cases drop the outer shadow to avoid double cards. */
.meta-list-page--compact {
  height: auto;
  box-shadow: none;

  /* [2026-12-05 前端分层] .toolbar 现在渲染在 MetaListToolbar 内部，用 :deep() 保持覆盖 */
  :deep(.toolbar) {
    padding: var(--spacing-xs) var(--spacing-sm);
  }

  /* [FIX 2026-10-14 embedded 模式分页器被顶出视口]
     原 flex:none → table-section 取 el-table 的 max-height 固定 420px，
     遇到同页还有其它固定高区块时必然放不下：审计日志页概览区 326~385px，
     900px 视口下 768-326-420 = 22px 余量，meta-list-page 被压到 283px
     而内容 513px → 溢出 230px 把 49px 分页器顶到视口外（360px 屏需下滚 173px）。
     改 0 1 auto：仍不主动拉伸（保持 compact 紧凑观感），但允许在空间
     不足时收缩，溢出归零、分页器常驻底部。min-height 保底避免被压成 0。 */
  .table-section {
    flex: 0 1 auto;
    min-height: 160px;
  }

  /* [2026-12-05 前端分层] .pagination-wrapper 现在渲染在 MetaListPagination 内部 */
  :deep(.pagination-wrapper) {
    padding: var(--spacing-sm) var(--spacing-md);
    background: transparent;
  }

  :deep(.el-table) {
    font-size: 13px;

    .el-table__header th {
      padding: 8px 0;
    }

    .el-table__body td {
      padding: 6px 0;
    }
  }
}
</style>