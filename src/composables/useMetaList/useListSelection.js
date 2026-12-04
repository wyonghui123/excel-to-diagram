/**
 * useMetaList/useListSelection.js - T15 拆分：selection 函数组
 *
 * 仅承载函数。所有 ref/computed 由 useMetaList/index.js 创建并通过 ctx 注入，
 * 保证同一 useMetaList() 调用内响应式状态只有一份（ref 身份不变）。
 */

import { nextTick, unref, isRef } from 'vue'

export function createListSelection(ctx) {
  const {
    metaConfig,
    columns,
    filterFields,
    apiFilterConfigs,
    visibleFilterFields,
    permissionDenied,
    toolbarActions,
    toolbarRightActions,
    rowActions,
    batchActions,
    exportFields,
    importOptions,
    data,
    actionAvailability,
    actionEvalFailed,
    loading,
    pagination,
    filteredTotalCount,
    sortInfo,
    filterValues,
    contextFilters,
    headerFilterValues,
    selectedRows,
    selectedIds,
    isAllPagesSelected,
    MAX_SELECTION_LIMIT,
    selectionLimitHit,
    showExportDialog,
    showImportDialog,
    searchFields,
    keyword,
    visibleColumns,
    totalSelectedCount,
    currentPageSelectedCount,
    defaultSort,
    paginationConfig,
    filterDisplayModeConfig,
    exportFilters,
    inlineEditConfig,
    inlineEditMode,
    draftValues,
    editingCell,
    hoveredCell,
    hasUnsavedChanges,
    navigableAssociations,
    config,
    runtime,
    boService,
    metaService,
    dateFormatService,
    listActionStore,
    callPost,
    i18nT,
    ElMessage,
    ElMessageBox,
    ElNotification,
    isInternalProp,
    transformFilters,
    backfillColumnFilterType,
    getDefaultFilterValues,
    addFilterParam,
    buildFilterQueryParams,
    mergeFilters,
    _addExportFilterParamSvc,
    _transformColumnsSvc,
    _inferColumnPrioritySvc,
    _transformActionsSvc,
    _inferActionPositionSvc,
    _mapVariantSvc,
    _inferColumnWidthSvc,
    _fixDatetimeColumnsSvc,
    _enrichColumnsWithFieldMetaSvc,
    _getDefaultOrderingSvc,
    _filterRowActionsSvc,
    _inferFieldEditConfigSvc,
    _isVisibleSvc,
    _isActionVisibleSvc,
    buildFetcher,
    _suggestKeyTemplateCodeSvc,
    _saveAllDraftsSvc,
    _getDraftCreatesSvc,
    evaluateCondition,
    can,
    utils,
    fieldPolicy,
    objectType: objectTypeRef,
    authStore: _authStore
  } = ctx
  const { handleError, _extractInlineAvailability, _dbgLog, _dbgTrace } = utils
  const { autoLoad, policyIsEditable, isNewRowCheck } = fieldPolicy


  /**
   * 处理行选择变更（批量操作用）
   * @param {Array} rows - 选中的行
   */
  function handleSelectionChange(rows) {
    selectedRows.value = rows

    const rowKey = config.rowKey || 'id'
    const currentPageIds = new Set(data.value.map(row => row[rowKey]))
    const newSet = new Set([...selectedIds.value].filter(id => !currentPageIds.has(id)))

    rows.forEach(row => {
      if (row[rowKey]) {
        newSet.add(row[rowKey])
      }
    })
    selectedIds.value = newSet
  }

  
  /**
   * 选择当前页所有行
   */
  function selectAllCurrentPage() {
    if (!data.value || data.value.length === 0) return

    const rowKey = config.rowKey || 'id'
    const newSet = new Set(selectedIds.value)
    data.value.forEach(row => {
      if (row[rowKey]) {
        newSet.add(row[rowKey])
      }
    })
    // [FR-008 v1] 选区上限保护
    if (newSet.size > MAX_SELECTION_LIMIT) {
      // 截断到上限, 标记 hit
      const truncated = new Set([...newSet].slice(0, MAX_SELECTION_LIMIT))
      selectedIds.value = truncated
      selectionLimitHit.value = true
      ElMessage.warning(
        i18nT('metaList.selectionLimitHit', '选中数量超过上限 {limit} 条, 已截断。请减少选区或分批操作。', { limit: MAX_SELECTION_LIMIT })
      )
    } else {
      selectedIds.value = newSet
    }

    selectedRows.value = [...data.value]
  }


  /**
   * 选择所有页（参考 Gmail 模式）
   */
  function selectAllPages() {
    isAllPagesSelected.value = true

    const rowKey = config.rowKey || 'id'
    const newSet = new Set(selectedIds.value)
    data.value.forEach(row => {
      if (row[rowKey]) {
        newSet.add(row[rowKey])
      }
    })
    // [FR-008 v1] 选区上限保护: Gmail 模式理论上选所有页, 但要防止 pagination.total 异常
    if (newSet.size > MAX_SELECTION_LIMIT) {
      const truncated = new Set([...newSet].slice(0, MAX_SELECTION_LIMIT))
      selectedIds.value = truncated
      selectionLimitHit.value = true
      ElMessage.warning(
        i18nT('metaList.selectionLimitHit', '选中数量超过上限 {limit} 条, 已截断。请减少选区或分批操作。', { limit: MAX_SELECTION_LIMIT })
      )
    } else {
      selectedIds.value = newSet
    }

    selectedRows.value = [...data.value]
  }

  
  /**
   * 清除所有选择
   */
  function clearAllSelection() {
    // 创建新的空 Set 以触发响应式更新
    selectedIds.value = new Set()
    selectedRows.value = []
    isAllPagesSelected.value = false
    // [FR-008 v1] 重置上限 hit 标志
    selectionLimitHit.value = false
  }


  // ======== 内部方法 ======

  /**
   * 恢复当前页的选择状态（跨页选择保留）
   * @private
   */
  function _restoreSelectionState() {
    if (selectedIds.value.size === 0 && !isAllPagesSelected.value) {
      selectedRows.value = []
      return
    }
    
    // 如果选择了所有页，当前页全部选中
    if (isAllPagesSelected.value) {
      selectedRows.value = [...data.value]
      return
    }
    
    // 根据 selectedIds 恢复当前页的选择状态
    const restoredRows = data.value.filter(row => 
      row.id && selectedIds.value.has(row.id)
    )
    
    selectedRows.value = restoredRows
  }

  return {
    handleSelectionChange,
    selectAllCurrentPage,
    selectAllPages,
    clearAllSelection,
    _restoreSelectionState
  }
}
