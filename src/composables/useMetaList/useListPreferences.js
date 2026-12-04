/**
 * useMetaList/useListPreferences.js - T15 拆分：preferences 函数组
 *
 * 仅承载函数。所有 ref/computed 由 useMetaList/index.js 创建并通过 ctx 注入，
 * 保证同一 useMetaList() 调用内响应式状态只有一份（ref 身份不变）。
 */

import { nextTick, unref, isRef } from 'vue'

export function createListPreferences(ctx) {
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
    authStore: _authStore,
    options
  } = ctx
  const { handleError, _extractInlineAvailability, _dbgLog, _dbgTrace } = utils
  const { autoLoad, policyIsEditable, isNewRowCheck } = fieldPolicy

  
  /**
   * 使用 FieldPolicy 判断字段是否可编辑
   * @param {Object} row - 行数据
   * @param {string} fieldName - 字段名
   * @returns {boolean}
   */
  function isCellEditable(row, fieldName) {
    if (!inlineEditConfig.value.enabled || !inlineEditMode.value) return false
    
    // 从 columns 中获取字段配置（单一事实来源）
    const column = columns.value.find(c => c.prop === fieldName || c.name === fieldName)
    if (!column) return false
    
    // 显式设置为 editable: false 的字段不可编辑
    if (column.editable === false) return false
    
    // 字段级隐藏配置
    if (column.hidden_in_detail === true) return false
    if (column.hidden_in_form === true) return false
    
    // 判断是否是新行（新增的行）
    const isNewRow = isNewRowCheck(row)
    
    // 使用 FieldPolicy 判断（如果可用）
    // 新行：所有字段都可编辑（除了 editable: false 的）
    // 现有行：immutable 字段不可编辑
    if (!isNewRow && column.immutable === true) return false
    
    // 使用 policyIsEditable 进行更精确的判断
    const mutability = metaConfig.value?.semantics?.mutability || null
    return policyIsEditable(fieldName, row, mutability)
  }

  
  /**
   * 解析 inlineEdit 配置
   * @private
   */
  function _parseInlineEditConfig(listConfig) {
    const inlineEdit = options.inlineEdit || listConfig?.inlineEdit || {}
    
    inlineEditConfig.value = {
      enabled: inlineEdit.enabled === true,
      mode: inlineEdit.mode || 'quick',
      autoSave: inlineEdit.autoSave === true,
      toolbarPosition: inlineEdit.toolbarPosition || 'bottom'
    }
  }

  
  /**
   * 启用编辑模式
   * @param {boolean} directEdit - 是否直接进入编辑状态，编辑第一个可编辑单元格
   */
  function enableInlineEdit(directEdit = false) {
    if (!inlineEditConfig.value.enabled) return
    inlineEditMode.value = true
    
    // 直接进入编辑状态：编辑第一个可编辑单元格
    if (directEdit && data.value.length > 0) {
      const firstRow = data.value[0]
      const firstEditableField = columns.value.find(col => 
        col.prop && isCellEditable(firstRow, col.prop)
      )
      if (firstEditableField) {
        startEditCell(firstRow, firstEditableField.prop)
      }
    }
  }


  /**
   * 添加新行（用于 inline 新增）
   * @returns {Object} 新行的初始数据
   */
  /**
   * 添加新行（用于 inline 新增）
   * @param {Object} extraData - 额外数据，如关联字段
   * @returns {Object} 新行的初始数据
   */
  function addNewRow(extraData = {}) {
    const newRow = {
      _isNew: true,
      id: `__new_${Date.now()}__`
    }
    
    columns.value.forEach(col => {
      if (col.prop && col.defaultValue !== undefined) {
        newRow[col.prop] = col.defaultValue
      }
    })
    
    Object.keys(filterValues.value)
      .filter(key => !ctx.query.isVueInternalProp(key))
      .forEach(key => {
        if (key.endsWith('_id') && !newRow.hasOwnProperty(key)) {
          newRow[key] = filterValues.value[key]
        }
      })
    
    Object.assign(newRow, extraData)
    
    const rowDrafts = {}
    Object.keys(newRow).forEach(key => {
      if (key.startsWith('_') || key === 'id') return
      const column = columns.value.find(c => c.prop === key || c.name === key)
      if (column && !isCellEditable(newRow, key)) return
      rowDrafts[key] = newRow[key]
    })
    draftValues.value.set(newRow.id, rowDrafts)
    draftValues.value = new Map(draftValues.value)
    
    newRow._initialValues = { ...rowDrafts }
    
    data.value = [newRow, ...data.value]
    
    if (inlineEditMode.value) {
      const firstEditableField = columns.value.find(col => 
        col.prop && isCellEditable(newRow, col.prop)
      )
      if (firstEditableField) {
        nextTick(() => {
          startEditCell(newRow, firstEditableField.prop)
        })
      }
    }
    
    _suggestKeyTemplateCode(newRow)
    
    return newRow
  }

  
  async function _suggestKeyTemplateCode(newRow) {
    // 业务逻辑下沉到 keyTemplateService（PR 4）
    const result = await _suggestKeyTemplateCodeSvc(
      newRow,
      filterValues.value,
      draftValues.value,
      boService,
      config,
      ctx.query.isVueInternalProp
    )
    // 触发响应式更新（service 是纯函数，调用方负责）
    if (result.success && result.shouldUpdateDraft) {
      draftValues.value = new Map(draftValues.value)
    }
  }

  
  /**
   * 禁用编辑模式（会提示保存）
   */
  async function disableInlineEdit() {
    if (hasUnsavedChanges.value) {
      try {
        await ElMessageBox.confirm(
          i18nT('metaList.discardChangesMessage', '有未保存的修改，是否放弃？'),
          i18nT('metaList.discardChangesTitle', '提示'),
          { type: 'warning', confirmButtonText: i18nT('metaList.discardChangesConfirm', '放弃'), cancelButtonText: i18nT('common.cancel', '取消') }
        )
      } catch {
        return false
      }
    }
    cancelInlineEdit()
    inlineEditMode.value = false
    return true
  }

  
  /**
   * 开始编辑单元格
   */
  function startEditCell(row, fieldName) {
    editingCell.value = { rowId: row.id, fieldName }
  }

  
  /**
   * 结束当前单元格编辑
   */
  function finishEditCell(save = true) {
    if (!editingCell.value) return
    
    const { rowId, fieldName } = editingCell.value
    
    if (!save) {
      cancelCellEdit(rowId, fieldName)
    }
    
    editingCell.value = null
  }

  
  /**
   * 更新单元格草稿值
   */
  function updateDraftValue(rowId, fieldName, newValue) {
    let rowDrafts = draftValues.value.get(rowId)
    if (!rowDrafts) {
      rowDrafts = {}
      draftValues.value.set(rowId, rowDrafts)
    }
    rowDrafts[fieldName] = newValue
    
    // 触发响应式更新
    draftValues.value = new Map(draftValues.value)
  }

  
  /**
   * 取消单元格编辑
   */
  function cancelCellEdit(rowId, fieldName) {
    const rowDrafts = draftValues.value.get(rowId)
    if (rowDrafts) {
      delete rowDrafts[fieldName]
      if (Object.keys(rowDrafts).length === 0) {
        draftValues.value.delete(rowId)
      }
      draftValues.value = new Map(draftValues.value)
    }
  }


  /**
   * 移除一个未保存的新行 (本地操作，不调后端)
   *
   * 背景: 用户在 inline edit 模式中点 "+ 新增" 后未填字段就点行级 "删除",
   * 应该本地从 data 中过滤掉 (该 row 是 _isNew=true 临时行, 后端没有对应记录)。
   * 修复 BUG: 之前 executeDelete 会调 boService.delete('version', '__new_xxx')
   * 触发 404/500。
   *
   * @param {string|number} rowId - 要移除的 row id
   * @returns {boolean} - 是否成功移除
   */
  function removeNewRow(rowId) {
    if (rowId === null || rowId === undefined) return false
    const rowIdStr = String(rowId)
    const targetRow = data.value.find(r => String(r.id) === rowIdStr)
    if (!targetRow) return false

    // 仅允许移除 _isNew=true 的临时行 (防误删已保存数据)
    const isNew = targetRow._isNew === true || rowIdStr.startsWith('__new_')
    if (!isNew) return false

    // 清理 draftValues
    draftValues.value.delete(rowIdStr)
    draftValues.value = new Map(draftValues.value)

    // 从 data 中过滤掉
    data.value = data.value.filter(r => String(r.id) !== rowIdStr)
    return true
  }


  /**
   * 取消所有编辑
   */
  function cancelInlineEdit() {
    const newRowsToRemove = data.value.filter(row => row._isNew === true)
    if (newRowsToRemove.length > 0) {
      newRowsToRemove.forEach(newRow => {
        draftValues.value.delete(newRow.id)
      })
      data.value = data.value.filter(row => row._isNew !== true)
    }
    draftValues.value.clear()
    draftValues.value = new Map()
    editingCell.value = null
  }

  
  /**
   * 获取所有待创建的新增行 payload（不含 id 等系统字段）
   * 供父组件收集子数据后调用 deepInsert 使用
   * @returns {Array} 待创建行的 payload 数组
   *
   * 业务逻辑下沉到 draftPersistService（PR 4）
   */
  function getDraftCreates() {
    return _getDraftCreatesSvc(draftValues.value, data.value)
  }


  /**
   * 保存所有编辑
   *
   * 业务逻辑下沉到 draftPersistService（PR 4）
   */
  async function saveDraftValues() {
    loading.value = true
    try {
      // [FIX] callPost 已在 useMetaList 顶层 setup 上下文中通过 useBoAction() 解构得到
      const result = await _saveAllDraftsSvc({
        objectType: objectTypeRef.value,  // [FR-003] ref 化：使用 .value 获取当前值
        draftValues: draftValues.value,
        data: data.value,  // C2 修复：传 array 而非 ref
        callPost,
        showMessage: ElMessage,
      })

      // C2 修复：composable 负责应用 toRemove（service 不直接操作 ref）
      if (result.toRemove && result.toRemove.length > 0) {
        const toRemoveIds = new Set(
          result.toRemove.filter(r => r.removeFromData).map(r => String(r.rowId))
        )
        if (toRemoveIds.size > 0) {
          data.value = data.value.filter(row => !toRemoveIds.has(String(row.id)))
        }
      }

      if (result.success) {
        draftValues.value.clear()
        draftValues.value = new Map()
        await ctx.query.refresh()
      } else {
        throw new Error(result.error || '保存失败')
      }
    } catch (e) {
      handleError('保存修改', e)
      throw e
    } finally {
      loading.value = false
    }
  }

  
  /**
   * 获取字段编辑配置
   */
  function getFieldEditConfig(fieldName) {
    const column = columns.value.find(c => c.prop === fieldName || c.name === fieldName)
    return _inferFieldEditConfigSvc(column)
  }

  
  /**
   * 获取单元格显示值（优先草稿值）
   */
  function getCellValue(row, fieldName) {
    const draftRow = draftValues.value.get(row.id)
    if (draftRow && fieldName in draftRow) {
      return draftRow[fieldName]
    }
    // [DECORATIVE] [NEW] v1.2 / FR-3.3: 优先读后端注入的 display_values（如 FK 显示名、枚举标签）
    if (row?.display_values?.[fieldName] !== undefined) {
      return row.display_values[fieldName]
    }
    return row[fieldName]
  }

  
  /**
   * 判断单元格是否正在编辑
   */
  function isEditing(rowId, fieldName) {
    return editingCell.value?.rowId === rowId && editingCell.value?.fieldName === fieldName
  }

  
  /**
   * 判断单元格是否被悬停
   */
  function isHovered(rowId, fieldName) {
    return hoveredCell.value?.rowId === rowId && hoveredCell.value?.fieldName === fieldName
  }

  
  /**
   * 设置悬停单元格
   */
  function setHoveredCell(rowId, fieldName) {
    hoveredCell.value = { rowId, fieldName }
  }

  
  /**
   * 清除悬停状态
   */
  function clearHoveredCell() {
    hoveredCell.value = null
  }


  async function getNavigableAssociations() {
    return navigableAssociations.value
  }


  async function batchGetAssociationCounts(associationName) {
    if (selectedIds.value.size === 0) return {}
    const ids = Array.from(selectedIds.value)
    try {
      const result = await boService.batchQueryAssociations(objectTypeRef.value, associationName, {
        source_ids: ids,
        page: 1,
        page_size: 1
      })
      if (result.success && result.data?.counts) {
        return result.data.counts
      }
      return {}
    } catch (e) {
      return {}
    }
  }

  return {
    isCellEditable,
    _parseInlineEditConfig,
    enableInlineEdit,
    addNewRow,
    _suggestKeyTemplateCode,
    disableInlineEdit,
    startEditCell,
    finishEditCell,
    updateDraftValue,
    cancelCellEdit,
    removeNewRow,
    cancelInlineEdit,
    getDraftCreates,
    saveDraftValues,
    getFieldEditConfig,
    getCellValue,
    isEditing,
    isHovered,
    setHoveredCell,
    clearHoveredCell,
    getNavigableAssociations,
    batchGetAssociationCounts
  }
}
