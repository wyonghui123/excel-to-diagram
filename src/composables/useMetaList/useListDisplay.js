/**
 * useMetaList/useListDisplay.js - T15 拆分：display 函数组
 *
 * 仅承载函数。所有 ref/computed 由 useMetaList/index.js 创建并通过 ctx 注入，
 * 保证同一 useMetaList() 调用内响应式状态只有一份（ref 身份不变）。
 */

import { nextTick, unref, isRef } from 'vue'
import { pickVariantName } from '@/utils/variantAccess'
import { useAuthStore } from '@/stores/authStore'

export function createListDisplay(ctx) {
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
    // [N3c-2 2026-12-14] 当前视图名（ref，运行期可切换；默认取 options.viewName）
    viewName,
    authStore: _authStore
  } = ctx
  const { handleError, _extractInlineAvailability, _dbgLog, _dbgTrace } = utils
  const { autoLoad, policyIsEditable, isNewRowCheck } = fieldPolicy
  let _uiMetaFallbackWarned = false

  /** [N3c] 登录角色（字符串或 {name}）；无 pinia 上下文（单测/预览）时返回空数组，不抛错 */
  function _userRoles() {
    try {
      return useAuthStore()?.user?.roles || []
    } catch {
      return []
    }
  }


  /**
   * 加载元数据配置
   * @private
   */
  async function _loadMetaConfig() {
    if (!objectTypeRef.value) {
      console.warn('[useMetaList] [WARNING] _loadMetaConfig: objectType 为空')
      return
    }

    // [T13-9 2026-11-13] 优先聚合端点 ui-meta；其内部已含失败回退旧 3 端点（§13.8）
    try {
      let uiMeta = await metaService.getUiMeta(objectTypeRef.value, { view: viewName.value })
      // [N3c 2026-12-14] 角色默认变体：仅在对象声明 variant_access 且未显式指定视图时生效。
      //   命中时以 ?view= 再取一次（该对象才多一次请求）；未命中/未声明 ⇒ 请求链路不变。
      if (!viewName.value) {
        const roleVariant = pickVariantName(uiMeta, _userRoles)
        if (roleVariant) {
          uiMeta = await metaService.getUiMeta(objectTypeRef.value, { view: roleVariant })
        }
      }
      if (uiMeta && typeof uiMeta === 'object') {
        // [N3c-3 2026-12-14] 失效深链自愈：显式请求的视图未被后端采用（回落 default）时，
        //   把 viewName 校正为实际生效值，避免「状态说视图 A、数据是基础视图」。
        //   未显式请求（viewName 为空）或响应缺少 meta.effective_view 时不处理，行为不变。
        const requestedView = viewName.value
        const effectiveView = uiMeta.meta?.effective_view
        if (requestedView && typeof effectiveView === 'string' && effectiveView && effectiveView !== requestedView) {
          viewName.value = effectiveView === 'default' ? null : effectiveView
        }
        metaConfig.value = {
          ...uiMeta,
          list: {
            ...(uiMeta.list || {}),
            // 顶层 filters（ui-meta 形状）优先；兼容 list.filters，保证筛选器可用
            filters: uiMeta.filters || (uiMeta.list && uiMeta.list.filters) || []
          }
        }
        _transformMetaToComponentFormat()
        return
      }
      console.warn(`[useMetaList] [WARNING] ${objectTypeRef.value} 的 ui-meta 返回为空`)
    } catch (e) {
      // 迁移期兼容：ui-meta 不可用时回退 legacy view-config（§13.8）
      if (!_uiMetaFallbackWarned) {
        _uiMetaFallbackWarned = true
        console.warn(`[useMetaList] [WARNING] ui-meta 加载失败, 回退 getViewConfig (${objectTypeRef.value}):`, e?.message || e)
      }
    }

    try {
      const result = await metaService.getViewConfig(objectTypeRef.value)

      if (result.success && result.data) {
        metaConfig.value = result.data

        _transformMetaToComponentFormat()
        return
      } else {
        console.warn(`[useMetaList] [WARNING] 无法加载 ${objectTypeRef.value} 的元数据: success=${result?.success}, data存在=${!!result?.data}, message=${result?.message || 'none'}`)
      }
    } catch (e) {
      console.error(`[useMetaList] [X] 加载元数据失败 (${objectTypeRef.value}):`, e)
    }

    console.warn(`[useMetaList] [WARNING] 元数据加载失败，使用空配置回退`)
    metaConfig.value = {
      list: {
        columns: [],
        actions: [],
        filters: []
      }
    }

    _transformMetaToComponentFormat()
  }


  /**
   * 将元数据转换为组件格式
   * @private
   */
  function _transformMetaToComponentFormat() {
    if (!metaConfig.value) {
      console.error('[useMetaList] [X] metaConfig 为空，无法转换')
      return
    }
    
    const listConfig = metaConfig.value.list || metaConfig.value
    
    // 转换列定义
    if (listConfig.tableColumns || listConfig.columns) {
      columns.value = _transformColumns(listConfig.tableColumns || listConfig.columns, listConfig)
        .filter(col => _isVisibleSvc(col, null))
    } else {
      console.warn('[useMetaList] [WARNING] 未找到列定义 (tableColumns/columns)')
    }
    
    // 转换过滤器
    if (listConfig.filterFields || listConfig.filters) {
      filterFields.value = ctx.query._transformFilters(listConfig.filterFields || listConfig.filters)
    }
    
    // 用后端 filters 数组的类型信息回填 columns 的 filter_type
    // 后端 _auto_generate_filters 已正确推断类型（date_range/number_range/select），
    // 但这些信息只在 filters 数组中，columns 的 filter_type 为空
    _backfillColumnFilterType(listConfig)
    
    // 用字段元数据信息回填 columns 的 businessKey / valueHelp 等
    _enrichColumnsWithFieldMeta(listConfig)
    
    // 最终修正：datetime 后缀字段无条件设为 datetime 类型
    // （_enrichColumnsWithFieldMeta 可能会用空 type 覆盖 _transformColumns 的设置）
    _fixDatetimeColumns()
    
    // 转换操作按钮
    if (listConfig.actions) {
      const allActions = _transformActions(listConfig.actions)
      toolbarActions.value = allActions.filter(
        a => a.position === 'toolbar' && _isActionVisibleSvc(a, null))
      const EXCLUDED_ROW_ACTIONS = ['view', 'detail', 'edit', 'update']
      rowActions.value = allActions.filter(a => 
        (a.position === 'row' || !a.position) && 
        !EXCLUDED_ROW_ACTIONS.some(ex => a.key?.toLowerCase().includes(ex))
      )
    }

    if (config.rowActionsOverride) {
      rowActions.value = unref(config.rowActionsOverride)
    }

    const toolbarOverride = unref(config.toolbarActionsOverride)
    // 空数组 [] 应该被视为显式清空操作，而不是走默认逻辑
    if (toolbarOverride !== undefined && toolbarOverride !== null) {
      toolbarActions.value = toolbarOverride
    } else {
      // 转换头部操作（只有在没有 override 时才处理）
      if (listConfig.headerActions) {
        const transformed = _transformActions(listConfig.headerActions)
        // 分离 toolbar-left 和 toolbar-right 的按钮
        const leftActions = transformed.filter(a => a.position === 'toolbar' || !a.position)
        const rightActions = transformed.filter(a => a.position === 'toolbar-right')
        
        // toolbar-left 按钮放左边
        toolbarActions.value = [
          ...leftActions.map(a => ({ ...a, position: 'toolbar' })),
          ...toolbarActions.value
        ]
        
        // toolbar-right 按钮单独存储
        toolbarRightActions.value = rightActions.map(a => ({ ...a, position: 'toolbar-right' }))
      }
    }
    
    // 加载批量操作配置
    if (listConfig.batch_actions || listConfig.batchActions) {
      batchActions.value = _transformActions(listConfig.batch_actions || listConfig.batchActions)
    }
    
    // 应用批量操作覆盖
    const batchOverride = unref(config.batchActionsOverride)
    // 空数组 [] 应该被视为显式清空操作，而不是走默认逻辑
    if (batchOverride !== undefined && batchOverride !== null) {
      batchActions.value = batchOverride
    }
    
    // 加载导出字段配置
    if (listConfig.exportOptions?.includeFields) {
      exportFields.value = listConfig.exportOptions.includeFields.map(field => {
        const col = columns.value.find(c => c.key === field)
        return {
          key: field,
          label: col?.label || col?.title || field
        }
      })
    }
    
    // 加载导入选项配置
    if (listConfig.importOptions) {
      importOptions.value = listConfig.importOptions
    }
    
    // 根据 import_export.import_enabled 自动添加导入按钮
    const importExport = metaConfig.value.import_export || metaConfig.value.ui_view_config?.import_export
    if (importExport?.import_enabled) {
      const hasImportAction = toolbarActions.value.some(a => 
        a.key?.toLowerCase() === 'import' || a.key?.toLowerCase().includes('import')
      )
      if (!hasImportAction) {
        toolbarActions.value.push({
          key: 'import',
          label: '导入',
          icon: 'upload',
          variant: 'default',
          position: 'toolbar'
        })
      }
    }
    
    // 根据 import_export.export_enabled 自动添加导出按钮（如果不存在）
    if (importExport?.export_enabled !== false) {
      const hasExportAction = toolbarRightActions.value.some(a => 
        a.key?.toLowerCase() === 'export' || a.key?.toLowerCase().includes('export')
      )
      if (!hasExportAction) {
        toolbarRightActions.value.push({
          key: 'export',
          label: '导出',
          icon: 'download',
          variant: 'default',
          position: 'toolbar-right'
        })
      }
    }

    // 解析 Inline Edit 配置
    ctx.preferences._parseInlineEditConfig(listConfig)
    
    // 加载搜索字段配置（单一事实原则：从元数据获取）
    if (listConfig.searchFields && Array.isArray(listConfig.searchFields)) {
      searchFields.value = listConfig.searchFields.map(field => {
        const col = columns.value.find(c => c.key === field || c.field === field)
        return {
          field: field,
          label: col?.label || col?.title || field
        }
      })
    }
    
    // 设置默认过滤器值
    ctx.query._initDefaultFilterValues()
    
    // 设置默认排序
    if (defaultSort.value) {
      sortInfo.value = defaultSort.value
    }
  }


  /**
   * 转换列定义为 Element Plus 格式
   * @private
   * @param {Array} yamlColumns - YAML 定义的列
   * @param {Object} [listConfig] - 列表配置(用于取 fields + columnOrder)
   * @returns {Array} el-table-column 配置数组
   */
  function _transformColumns(yamlColumns, listConfig) {
    // 优先使用 listConfig.fields(API 端有), 回退到 metaConfig.value.fields
    const fields = (listConfig && Array.isArray(listConfig.fields) && listConfig.fields.length > 0)
      ? listConfig.fields
      : (metaConfig.value?.fields || [])
    // 列序配置: listConfig.columnOrder → metaConfig.value.ui_view_config.list.column_order
    const columnOrder = (listConfig && listConfig.columnOrder)
      || metaConfig.value?.ui_view_config?.list?.column_order
      || {}
    return _transformColumnsSvc(yamlColumns, {
      filterDisplayMode: filterDisplayModeConfig.value,
      fields,
      columnOrder,
    })
  }


  /**
   * 自动推断列优先级（compact mode 使用）
   * - required: id、business_key、display_name 等必须展示的列
   * - default: 常规辅助列
   * - optional: datetime、系统字段等仅完整页展示的列
   * @private
   */
  function _inferColumnPriority(col) {
    return _inferColumnPrioritySvc(col)
  }


  /**
   * 转换操作按钮为统一格式
   * @private
   * @param {Array} yamlActions - YAML 定义的操作
   * @returns {Array} 统一格式 actions
   */
  function _transformActions(yamlActions) {
    return _transformActionsSvc(yamlActions)
  }


  /**
   * 智能推断操作位置（参考 SAP Fiori 和 Salesforce Lightning）
   * @private
   * @param {Object} action - 操作配置
   * @returns {String} 推断的位置：toolbar | row | batch
   */
  function _inferActionPosition(action) {
    return _inferActionPositionSvc(action)
  }


  /**
   * 映射变体名称到 Element Plus button type
   * @private
   * @param {String} variant - 原始变体名称
   * @param {String} position - 操作位置：toolbar | row | batch
   * @returns {String} Element Plus button type
   */
  function _mapVariant(variant, position = 'row') {
    return _mapVariantSvc(variant, position)
  }


  function _backfillColumnFilterType(listConfig) {
    // 优先使用 API 返回的 filters（包含正确的 filter_type）
    const apiFilters = apiFilterConfigs.value || []
    // 回退到 listConfig 中的 filters
    const configFilters = listConfig.filterFields || listConfig.filters || []
    // API filters 优先
    const rawFilters = apiFilters.length > 0 ? apiFilters : configFilters
    backfillColumnFilterType(columns.value, rawFilters)
    // 触发响应式更新 - 使用 splice 来替换整个数组
    columns.value.splice(0, columns.value.length, ...columns.value)
  }


  /**
   * [FIX 2026-06-14] 按 config.excludeColumnKeys 过滤列定义
   * 适用场景: 子对象 children 列表 (如 product → version) 隐藏冗余的父对象列
   * @private
   * @param {Array} cols - 原始列定义数组 (从 yaml 来的格式)
   * @returns {Array} 过滤后的列定义
   */
  function _applyExcludeColumnKeys(cols) {
    if (!config.excludeColumnKeys || config.excludeColumnKeys.length === 0) return cols
    if (!Array.isArray(cols) || cols.length === 0) return cols
    const excludeSet = new Set(config.excludeColumnKeys)
    return cols.filter(col => {
      const k = col.key || col.field
      return !excludeSet.has(k)
    })
  }


  /**
   * 最终修正：确保所有 datetime 后缀字段 type='datetime'
   * 无论 _transformColumns 或 _enrichColumnsWithFieldMeta 如何设置
   * @private
   */
  function _fixDatetimeColumns() {
    _fixDatetimeColumnsSvc(columns.value)
  }


  /**
   * 用字段元数据信息回填 columns
   * 包括 businessKey、valueHelp 等字段级元数据
   * @private
   * @param {Object} listConfig - 列表配置（包含 fields 数组或从 metaConfig.fields 回退）
   */
  function _enrichColumnsWithFieldMeta(listConfig) {
    const fields = (listConfig.fields && listConfig.fields.length > 0)
      ? listConfig.fields
      : (metaConfig.value?.fields || [])
    columns.value = _enrichColumnsWithFieldMetaSvc(columns.value, fields, metaConfig.value)
  }


  /**
   * 根据字段类型和内容推断列宽度
   * 参考 SAP Fiori、Salesforce Lightning、Material Design 最佳实践
   * @private
   * @param {Object} col - 列配置
   * @returns {Object} { width, minWidth }
   */
  function _inferColumnWidth(col) {
    return _inferColumnWidthSvc(col)
  }


  /**
   * [N3c-2 2026-12-14] 切换视图并重载元数据（只重载元数据，列表由调用方决定是否刷新）。
   * 同名切换视为无变化，直接返回 false，避免多余请求。
   * @param {string|null} name - 视图变体名；空 = 基础视图
   * @returns {Promise<boolean>} 是否发生了切换
   * @private
   */
  async function _setViewName(name) {
    const next = name || null
    if (viewName.value === next) return false
    viewName.value = next
    await _loadMetaConfig()
    return true
  }

  return {
    _loadMetaConfig,
    _setViewName,
    _transformMetaToComponentFormat,
    _transformColumns,
    _inferColumnPriority,
    _transformActions,
    _inferActionPosition,
    _mapVariant,
    _backfillColumnFilterType,
    _applyExcludeColumnKeys,
    _fixDatetimeColumns,
    _enrichColumnsWithFieldMeta,
    _inferColumnWidth
  }
}
