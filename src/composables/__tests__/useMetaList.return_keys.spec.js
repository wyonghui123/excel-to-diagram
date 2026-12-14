import { describe, it, expect } from 'vitest'
import { useMetaList } from '@/composables/useMetaList'

/**
 * T15 护栏：锁定 useMetaList() 运行时返回的键集合。
 * 拆分前 api_contract.spec.js 的 EXPECTED_PUBLIC_API 声明 85 项，但运行时实际返回 90 项
 * （多出 selectionConfig 等）。本快照以拆分前真实运行时键集合为准，防止拆分过程中
 * 漏搬/多搬任何对外 API。
 */
const EXPECTED_RETURN_KEYS = [
  'MAX_SELECTION_LIMIT',
  'addNewRow',
  'apiFilterConfigs',
  'batchActions',
  'batchGetAssociationCounts',
  'cancelInlineEdit',
  'clearAllSelection',
  'clearHoveredCell',
  'columns',
  'config',
  'contextFilters',
  'currentPageSelectedCount',
  'data',
  'defaultSort',
  'disableInlineEdit',
  'draftValues',
  'editingCell',
  'enableInlineEdit',
  'exportFields',
  'exportFilters',
  'filterDisplayModeConfig',
  'filterFields',
  'filterValues',
  'filteredTotalCount',
  'finishEditCell',
  'getCellValue',
  'getDraftCreates',
  'getFieldEditConfig',
  'getNavigableAssociations',
  'getRowActions',
  'handleAction',
  'handleBatchAction',
  'handleBatchDelete',
  'handleBatchExport',
  'handleBatchImport',
  'handleExportSuccess',
  'handleFilter',
  'handleHeaderFilter',
  'handleImportSuccess',
  'handlePageChange',
  'handlePageSizeChange',
  'handleSearch',
  'handleSelectionChange',
  'handleSortChange',
  'handleToolbarAction',
  'hasUnsavedChanges',
  'headerFilterValues',
  'hoveredCell',
  'importOptions',
  'init',
  'inlineEditConfig',
  'inlineEditMode',
  'isAllPagesSelected',
  'isCellEditable',
  'isEditing',
  'isHovered',
  'keyword',
  'loadList',
  'loading',
  'metaConfig',
  'navigableAssociations',
  'objectType',
  'pagination',
  'paginationConfig',
  'permissionDenied',
  'refresh',
  'removeNewRow',
  'resetFilters',
  'resetHeaderFilter',
  // [N3c-2 2026-12-14] 角色视图：索引 + 当前视图名 + 切换入口（未声明 variant_access 时索引为空）
  'roleViews',
  'rowActions',
  'saveDraftValues',
  'searchFields',
  'selectAllCurrentPage',
  'selectAllPages',
  'selectedIds',
  'selectedRows',
  'selectionConfig',
  'selectionLimitHit',
  'setContextFilters',
  'setHoveredCell',
  'setViewName',
  'showExportDialog',
  'showImportDialog',
  'sortInfo',
  'startEditCell',
  'toolbarActions',
  'toolbarRightActions',
  'totalSelectedCount',
  'updateDraftValue',
  'viewName',
  'visibleColumns',
  'visibleFilterFields',
]

describe('useMetaList 返回对象键集合（T15 拆分护栏）', () => {
  it('Object.keys(meta).sort() 与拆分前真实快照完全一致', () => {
    const meta = useMetaList('user', {})
    expect(Object.keys(meta).sort()).toEqual(EXPECTED_RETURN_KEYS)
  })

  it('关键方法存在且类型正确', () => {
    const meta = useMetaList('user', {})
    expect(typeof meta.loadList).toBe('function')
    expect(typeof meta.handleAction).toBe('function')
    expect(typeof meta.saveDraftValues).toBe('function')
  })
})