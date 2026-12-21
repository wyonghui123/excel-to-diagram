/**
 * useMetaList/useListActions.js - T15 拆分：actions 函数组
 *
 * 仅承载函数。所有 ref/computed 由 useMetaList/index.js 创建并通过 ctx 注入，
 * 保证同一 useMetaList() 调用内响应式状态只有一份（ref 身份不变）。
 */

import { nextTick, unref, isRef } from 'vue'
import { useListActionStore } from '@/stores/listActionStore'
import { isActionBlockedInReadonly } from '@/utils/viewContextParams'

// [T13-9 2026-11-13] 权限/条件/动作求值异常 fail-closed 的一次性上报标记（模块级，避免每次刷屏）
let _permissionEvalErrorReported = false
let _conditionEvalErrorReported = false
let _actionEvalErrorReported = false

export function createListActions(ctx) {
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
    hubViewContext,
    config,
    runtime,
    boService,
    metaService,
    dateFormatService,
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
  let _authStoreWarned = false

  // [OM-UI-P0 2026-12-19] 历史时点只读态：仅放行查看/导出类动作，写动作拦截并提示
  function _guardReadonlyAction(action) {
    if (!hubViewContext?.readonly) return false
    if (!isActionBlockedInReadonly(action)) return false
    ElMessage.warning('当前为历史时点只读视图，不可执行写操作')
    return true
  }


  /**
   * 处理操作按钮点击
   * @param {Object} actionInfo - 操作信息 { action, row }
   */
  async function handleAction(actionInfo) {
    const { action, row, rows } = actionInfo
    if (_guardReadonlyAction(action)) return
    
    try {
      // 处理导入导出操作（通用逻辑）
      if (action.key === 'export') {
        handleBatchExport()
        return
      }
      
      if (action.key === 'import') {
        handleBatchImport()
        return
      }
      
      // 处理批量删除操作（批量删除有自己的确认对话框，不要在这里再确认）
      if (action.key === 'batch_delete') {
        await handleBatchDelete()
        return
      }
      
      // 处理批量移除操作（由 AssociationSection 处理）
      if (action.key === 'batch_unassign') {
        return
      }
      
      // 如果有确认对话框配置
      if (action.confirmMessage && !await _showConfirm(action)) {
        return  // 用户取消
      }
      
      // 触发自定义事件（由页面组件处理具体逻辑）
      emitActionEvent(action, row)
    } catch (error) {
      handleError(`执行操作 ${action.key}`, error)
    }
  }


  /**
   * 处理工具栏按钮点击
   * @param {Object} action - 操作配置
   */
  async function handleToolbarAction(action) {
    if (_guardReadonlyAction(action)) return
    // 在 inline 编辑模式下，create 按钮应该触发内联新增行
    if (inlineEditMode.value && 
        (action.key === 'create' || action.key === '新建' || action.key === 'new')) {
      ctx.preferences.addNewRow()
      return
    }
    
    await handleAction({ action })
  }


  /**
   * 处理批量操作按钮点击
   * @param {Object} action - 操作配置
   */
  async function handleBatchAction(action) {
    if (_guardReadonlyAction(action)) return
    if (selectedRows.value.length === 0) {
      ElMessage.warning(i18nT('metaList.selectRowsFirst', '请先选择要操作的数据'))
      return
    }
    
    await handleAction({ action, rows: selectedRows.value })
  }


  /**
   * 处理批量删除
   *
   * 修复 (2026-06-13): 之前直接把所有 selectedIds 传给 boService.batchDelete,
   *   如果用户选中了新行 (_isNew=true / id 以 __new_ 开头), 后端会返回
   *   "记录不存在: version#__new_xxx" 400, 但这些新行只是客户端临时行,
   *   应该走本地 ctx.preferences.removeNewRow, 不调后端。
   *
   * 流程:
   *   1. 把 selectedIds 拆分为 newIds (临时行) 和 existingIds (已保存)
   *   2. newIds 走本地 ctx.preferences.removeNewRow (无 API 调用, 不会触发 400)
   *   3. existingIds 调 boService.batchDelete
   *   4. 根据 two 段结果汇总 success / failure message
   */
  async function handleBatchDelete() {
    if (hubViewContext?.readonly) {
      ElMessage.warning('当前为历史时点只读视图，不可执行写操作')
      return
    }
    if (selectedIds.value.size === 0) {
      ElMessage.warning(i18nT('metaList.selectDeleteFirst', '请选择要删除的记录'))
      return
    }

    const totalCount = selectedIds.value.size

    try {
      await ElMessageBox.confirm(
        i18nT('metaList.confirmDeleteMessage', '确定要删除选中的 {count} 条记录吗？', { count: totalCount }),
        i18nT('metaList.confirmDeleteTitle', '确认删除'),
        {
          confirmButtonText: i18nT('common.confirm', '确定'),
          cancelButtonText: i18nT('common.cancel', '取消'),
          type: 'warning'
        }
      )

      // 拆分: 临时行 (本地移除) vs 已保存行 (调后端)
      const newIds = []
      const existingIds = []
      for (const id of selectedIds.value) {
        const idStr = String(id)
        const isNewId = idStr.startsWith('__new_')
        // 通过 data 中的 row 二次校验 (更严格, 防止 selectedIds 漏判)
        const row = data.value.find(r => String(r.id) === idStr)
        const isNewRow = isNewId || (row && row._isNew === true)
        if (isNewRow) {
          newIds.push(idStr)
        } else {
          existingIds.push(id)
        }
      }

      // 1) 本地移除临时行 (无后端调用)
      let localRemovedCount = 0
      for (const id of newIds) {
        const removed = ctx.preferences.removeNewRow(id)
        if (removed) localRemovedCount += 1
      }

      // 2) 后端删除已保存行
      let apiResult = null
      if (existingIds.length > 0) {
        apiResult = await boService.batchDelete(objectTypeRef.value, existingIds)
      }

      // 3) 汇总结果
      if (apiResult && apiResult.success) {
        const deletedCount = (apiResult.success_count || existingIds.length) + localRemovedCount
        const successMsg = i18nT(
          'metaList.deleteSuccess',
          '成功删除 {count} 条记录',
          { count: deletedCount }
        )
        console.log('[useMetaList] 批量删除成功:', successMsg, { local: localRemovedCount, api: existingIds.length }, apiResult)
        ElNotification({
          title: i18nT('common.delete', '删除成功'),
          message: successMsg,
          type: 'success',
          duration: 4500,
          position: 'top-right',
          showClose: true,
        })
        ElMessage.success(successMsg)
        ctx.selection.clearAllSelection()
        await ctx.query.loadList()
      } else if (existingIds.length === 0) {
        // 全部是本地新行, 不需要 ctx.query.loadList
        const successMsg = i18nT(
          'metaList.deleteSuccess',
          '成功删除 {count} 条记录',
          { count: localRemovedCount }
        )
        ElMessage.success(successMsg)
        ctx.selection.clearAllSelection()
      } else {
        // 真实错误信息优先级: result.message > results[].message > errors[] > 兜底
        let errorMsg = apiResult?.message
        if (!errorMsg) {
          const resultsArr = apiResult?.data?.results || []
          const messagesFromResults = resultsArr.map(r => r?.message).filter(Boolean)
          if (messagesFromResults.length) errorMsg = messagesFromResults.join('; ')
        }
        if (!errorMsg && Array.isArray(apiResult?.errors) && apiResult.errors.length) {
          errorMsg = apiResult.errors
            .map(e => (typeof e === 'string' ? e : e?.message || JSON.stringify(e)))
            .join('; ')
        }
        if (!errorMsg) errorMsg = i18nT('metaList.deleteFailed', '删除失败')

        console.error('[useMetaList] 批量删除失败:', errorMsg, apiResult)
        ElNotification({
          title: i18nT('metaList.deleteFailedTitle', '删除失败'),
          message: errorMsg,
          type: 'error',
          duration: 6000,
          position: 'top-right',
          showClose: true,
        })
        ElMessage({
          message: errorMsg,
          type: 'error',
          duration: 6000,
          showClose: true,
        })
      }
    } catch (error) {
      if (error !== 'cancel') {
        console.error('[useMetaList] 批量删除失败:', error)
        ElMessage.error(error.message || i18nT('metaList.deleteFailed', '删除失败'))
      }
    }
  }


  /**
   * 处理批量导出
   */
  async function handleBatchExport() {
    try {
      await ctx.query.loadTotalCount()
      showExportDialog.value = true
    } catch (error) {
      handleError('打开导出对话框', error, { showMessage: false })
      showExportDialog.value = true
    }
  }


  /**
   * 处理批量导入
   */
  function handleBatchImport() {
    try {
      showImportDialog.value = true
    } catch (error) {
      handleError('打开导入对话框', error, { showMessage: false })
      showImportDialog.value = true
    }
  }

  
  /**
   * 处理导出成功
   * 注意：成功消息已在 ExportDialog 中显示，这里只处理关闭对话框
   */
  function handleExportSuccess(result) {
    showExportDialog.value = false
  }

  
  /**
   * 处理导入成功
   */
  async function handleImportSuccess(result) {
    const results = result?.results || {}
    let totalCount = 0
    for (const typeResult of Object.values(results)) {
      totalCount += (typeResult.success || 0) + (typeResult.deleted || 0)
    }
    ElMessage.success(i18nT('metaList.importSuccess', '导入完成，共处理 {count} 条数据', { count: totalCount }))
    showImportDialog.value = false
    await ctx.query.loadList()
  }


  /**
   * 获取行的可用操作（权限与条件由后端 actions/evaluate 批量判定）
   * @param {Object} row - 当前行数据
   * @returns {Array} 可用的行级操作
   *
   * [B1-2 2026-11-13] 判定下沉：后端 verdict 优先；后端结果缺失/请求失败 fail-closed。
   * 仅无 id 的新行（后端无法判定）才走本地兜底，兜底同样 fail-closed。
   */
  function getRowActions(row) {
    // [B1-2 2026-11-13] 批量判定失败 → 一律不渲染行级动作（fail-closed，不回退本地判定）
    if (actionEvalFailed.value) return []
    const rowId = row && row.id !== undefined && row.id !== null ? String(row.id) : null
    const availability = rowId ? actionAvailability.value?.[rowId] || null : null
    const resolveVerdict = (action) => {
      if (!availability) return null
      // [B1-2 2026-11-13] 元数据动作可能只有 key（transformActions 输出 key），统一 id || key
      const actionId = String(action?.id || action?.key || '').toLowerCase()
      return actionId ? availability[actionId] || null : null
    }

    // [B3 2026-11-17] verdict 命中 → 后端结论（条件已包含）；未命中 → 本地规则兜底。
    // 不把「本行没有该动作的 verdict」当成拒绝：父组件 extraRowActions 后端并不认识。
    const runFilter = (actions) => {
      if (!Array.isArray(actions) || !actions.length) return []
      const covered = []
      const uncovered = []
      for (const action of actions) {
        if (resolveVerdict(action)) covered.push(action)
        else uncovered.push(action)
      }
      const passed = new Set(_filterRowActionsSvc(
        covered, row, objectTypeRef.value, config.rowMutability,
        (action) => resolveVerdict(action)?.enabled === true,
        () => true))
      for (const action of _filterRowActionsSvc(
        uncovered, row, objectTypeRef.value, config.rowMutability,
        _checkPermission, _evaluateCondition)) {
        passed.add(action)
      }
      return actions.filter(action => passed.has(action) && _isActionVisibleSvc(action, row))
    }

    const builtin = runFilter(rowActions.value)
    if (!config.extraRowActions || config.extraRowActions.length === 0) return builtin
    return [...runFilter(config.extraRowActions), ...builtin]
  }


  /**
   * [B1-2 2026-11-13] 批量拉取行级动作可用性（后端权威判定）。
   * 失败/异常一律清空为 null → 行级动作 fail-closed 不渲染。
   * @private
   */
  async function refreshActionAvailability() {
    // [NFR-004] 与 ctx.query.loadList 共用版本号，丢弃过期的批量判定结果
    const version = runtime.loadVersion
    const objectType = objectTypeRef.value
    const rows = data.value || []
    const candidates = [...(rowActions.value || []), ...(config.extraRowActions || [])]
    // [B1-2 2026-11-13] 元数据动作可能只有 key（transformActions 输出 key），统一 id || key
    const actions = candidates
      .filter(action => action && (action.id || action.key))
      .map(action => ({
        id: action.id || action.key,
        permission: action.permission || '',
        condition: action.condition || ''
      }))
    const ids = rows
      .map(item => item && item.id)
      .filter(id => id !== undefined && id !== null)
    if (!objectType || !ids.length || !actions.length) {
      actionAvailability.value = null
      actionEvalFailed.value = false
      return
    }
    try {
      const res = await boService.evaluateActions(objectType, ids, actions)
      if (version !== runtime.loadVersion) return
      if (res?.success && res.data && typeof res.data === 'object') {
        actionAvailability.value = res.data
        actionEvalFailed.value = false
      } else {
        if (!_actionEvalErrorReported) {
          _actionEvalErrorReported = true
          console.error('[useMetaList] actions/evaluate 返回失败, 行级动作 fail-closed:', res?.message)
        }
        actionAvailability.value = null
        actionEvalFailed.value = true
      }
    } catch (e) {
      if (!_actionEvalErrorReported) {
        _actionEvalErrorReported = true
        console.error('[useMetaList] actions/evaluate 请求异常, 行级动作 fail-closed:', e)
      }
      actionAvailability.value = null
      actionEvalFailed.value = true
    }
  }


  /**
   * 显示确认对话框
   * @private
   * @param {Object} action - 操作配置
   * @returns {Promise<Boolean>} 用户是否确认
   */
  async function _showConfirm(action) {
    let message = action.confirmMessage
    if (message && message.includes('{row.')) {
      // 简单的模板替换（后续可改为更强大的模板引擎）
      message = message.replace(/\{row\.(\w+)\}/g, (match, key) => {
        return selectedRows.value[0]?.[key] || ''
      })
    }
    
    try {
      await ElMessageBox.confirm(message, action.confirmTitle || i18nT('metaList.confirmTitle', '确认操作'), {
        confirmButtonText: i18nT('common.confirm', '确定'),
        cancelButtonText: i18nT('common.cancel', '取消'),
        type: action.variant === 'danger' ? 'warning' : 'info'
      })
      return true
    } catch {
      return false
    }
  }


  /**
   * 权限检查 (统一走 permissionService.can)
   * @private
   * @param {Object} action - 操作配置 (含 .permission 权限字符串, 如 'user:delete')
   * @returns {Boolean} 是否有权限
   *
   * [P0-4 2026-07-25] 替代占位实现；[FR-009 2026-10-31] 收敛到统一判定入口
   *   - 优先级 1: action 无配置 permission → 视为公开操作, 返回 true
   *   - 优先级 2: authStore 已加载 → 调用 can(null, { permission, authStore })
   *   - 优先级 3: authStore 未加载 → fail-closed 返回 false（B1-2）
   *
   * 安全策略:
   *   - 后端 API 仍会做权威校验, 这里只是 UI 显隐控制
   *   - 即使这里返回 true, 后端拒绝时仍会 403
   */
  function _checkPermission(action) {
    if (!action.permission) return true
    if (!_authStore) {
      if (!_authStoreWarned) {
        _authStoreWarned = true
        console.error('[useMetaList] authStore 不可用, 权限检查 fail-closed（返回 false）')
      }
      return false
    }
    // 支持权限字符串或数组 (数组时任意一项满足即可)
    // [T13-9 2026-11-13] 权限求值异常 → fail-closed（原异常直接外抛会中断列表渲染）
    try {
      return can(null, { permission: action.permission, authStore: _authStore })
    } catch (e) {
      if (!_permissionEvalErrorReported) {
        _permissionEvalErrorReported = true
        console.error('[useMetaList] 权限求值异常, fail-closed（返回 false）:', e?.message || e)
      }
      return false
    }
  }


  /**
   * 条件表达式评估（支持多种格式）
   * @private
   * @param {String} condition - 条件表达式
   * @param {Object} row - 当前行数据
   * @returns {Boolean} 是否满足条件
   */
  function _evaluateCondition(condition, row) {
    if (!condition) return true
    // [T13-9 2026-11-13] 条件求值异常 → fail-closed（原异常直接外抛会中断列表渲染）
    try {
      return evaluateCondition(condition, row, 'row')
    } catch (e) {
      if (!_conditionEvalErrorReported) {
        _conditionEvalErrorReported = true
        console.error('[useMetaList] 条件求值异常, fail-closed（返回 false）:', e?.message || e)
      }
      return false
    }
  }


  /**
   * 触发操作事件（供外部监听）
   * @private
   */
  function emitActionEvent(action, row) {
    const listActionStore = useListActionStore()
    listActionStore.dispatchAction(objectTypeRef.value, action, row)
  }

  return {
    handleAction,
    handleToolbarAction,
    handleBatchAction,
    handleBatchDelete,
    handleBatchExport,
    handleBatchImport,
    handleExportSuccess,
    handleImportSuccess,
    getRowActions,
    refreshActionAvailability,
    _showConfirm,
    _checkPermission,
    _evaluateCondition,
    emitActionEvent
  }
}
