/**
 * useMetaList/useListQuery.js - T15 拆分：query 函数组
 *
 * 仅承载函数。所有 ref/computed 由 useMetaList/index.js 创建并通过 ctx 注入，
 * 保证同一 useMetaList() 调用内响应式状态只有一份（ref 身份不变）。
 */

import { nextTick, unref, isRef } from 'vue'
import { buildParamsFromContext } from '@/utils/viewContextParams'

export function createListQuery(ctx) {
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


  // ======== 核心方法 ========
  
  /**
   * 初始化：加载元数据并转换格式
   * @param {Array} columnsOverride - 列定义覆盖（compact mode）
   */
  async function init(columnsOverride) {
    if (!objectTypeRef.value) {
      console.warn(`[useMetaList] [WARNING] objectType 为空，跳过初始化`)
      data.value = []
      pagination.total = 0
      return
    }
    boService._clearCache(objectTypeRef.value)
    metaService.clearCache(objectTypeRef.value)
    try {
      const effectiveColumns = columnsOverride?.length ? columnsOverride : config.columnsOverride
      if (effectiveColumns) {
        // [FIX 2026-06-14] 先按 excludeColumnKeys 过滤再 transform,
        //   避免上游传了 columnsOverride + excludeColumnKeys 时两条规则相互干扰
        const filteredCols = ctx.display._applyExcludeColumnKeys(effectiveColumns)
        columns.value = ctx.display._transformColumns(filteredCols).filter(col => _isVisibleSvc(col, null))
        // 先加载元数据，确保 metaConfig.value 可用
        await ctx.display._loadMetaConfig()
        // [FIX-2026-06-08] ctx.display._loadMetaConfig() 内部会调 ctx.display._transformMetaToComponentFormat()
        //   无条件用 metaConfig 的 columns 覆盖 columns.value, 导致 columnsOverride 失效。
        //   重新应用 columnsOverride 保证 compact 模式自定义列生效。
        columns.value = ctx.display._transformColumns(filteredCols).filter(col => _isVisibleSvc(col, null))
        // 使用 metaConfig 来富化 columns
        if (metaConfig.value) {
          ctx.display._enrichColumnsWithFieldMeta(metaConfig.value.list || metaConfig.value)
        }
        ctx.display._fixDatetimeColumns()
        if (config.rowActionsOverride) {
          rowActions.value = config.rowActionsOverride
        }
        try {
          if (batchActions.value.length === 0 && (metaConfig.value?.list?.batch_actions || metaConfig.value?.list?.batchActions)) {
            const listConfig = metaConfig.value.list
            batchActions.value = ctx.display._transformActions(listConfig.batch_actions || listConfig.batchActions)
          }
        } catch (e) {
          // ignore
        }
        if (config.autoLoad || columns.value.length > 0) {
          await loadList()
        }
        return
      }

      await ctx.display._loadMetaConfig()

      // [FIX 2026-06-14] 在 ctx.display._loadMetaConfig() 之后应用 excludeColumnKeys 过滤
      // 场景: product → version children 列表隐藏冗余的 product_name/product_id/product_code
      if (config.excludeColumnKeys && config.excludeColumnKeys.length > 0 && columns.value.length > 0) {
        const excludeSet = new Set(config.excludeColumnKeys)
        columns.value = columns.value.filter(col => {
          const k = col.key || col.field || col.prop
          return !excludeSet.has(k)
        })
      }

      // [DECORATIVE] [NEW] v1.3 / FR-6.1: 激活 field-policies API
      if (objectTypeRef.value && autoLoad) {
        autoLoad(objectTypeRef.value, 'read').catch(e => {
          console.warn('[useMetaList] autoLoad field-policies failed:', e)
        })
      }

      const hasColumns = columns.value && columns.value.length > 0
      const shouldAutoLoad = config.autoLoad || hasColumns
      if (shouldAutoLoad) {
        if (hasColumns) {
          await loadList()
        } else {
          console.warn(`[useMetaList] [WARNING] columns为空，跳过loadList。metaConfig.list:`, JSON.stringify(metaConfig.value?.list?.columns || metaConfig.value?.list?.tableColumns || null))
          data.value = []
          pagination.total = 0
        }
      } else {
        data.value = []
        pagination.total = 0
      }
    } catch (error) {
      console.error(`[useMetaList] [X] 初始化失败 (${objectTypeRef.value}):`, error)
      ElMessage.error(i18nT('metaList.loadListConfigFailed', '加载列表配置失败'))
    }
  }


  /**
   * 加载列表数据
   * @param {Object} extraParams - 额外查询参数
   */
  async function loadList(extraParams = {}) {
    if (!objectTypeRef.value) {
      console.warn(`[useMetaList] [WARNING] loadList: objectType 为空，跳过`)
      data.value = []
      pagination.total = 0
      loading.value = false
      return
    }
    // [NFR-004] 竞态安全：递增版本号
    const version = ++runtime.loadVersion
    loading.value = true
    
    try {
      const params = _buildQueryParams(extraParams)

      // [M1] 未显式传 fetcher 时消费 YAML 的 list.data_source（audit_log 等只读对象）
      // [OM-UI-P0 2026-12-19] data_source.params_from_context（仅 as_of/include_history）
      //   从注入的视图上下文取值；旧页面无注入或未声明映射时参数零变化。
      const declared = metaConfig.value?.list?.data_source
      const fetcher = config.fetcher || (declared
        ? buildFetcher(declared, () => ({
          ...(declared.query || {}),
          ...buildParamsFromContext(declared.params_from_context, hubViewContext)
        }))
        : null)
      const result = await (fetcher
        ? fetcher({ page: pagination.current, pageSize: pagination.pageSize, ...params })
        : boService.query(objectTypeRef.value, params))
      // [NFR-004] 竞态检查：如果期间又触发了新的 loadList，丢弃本次结果
      if (version !== runtime.loadVersion) {
        // [FIX 2026-09-04] stale 是设计内行为 (NFR-004 竞态守卫), 切 tab / 高频筛选时
        //   频繁触发, 产线刷屏 ~7 条/会话. 改为 _dbgTrace (debug 模式可看, 产线静默).
        _dbgTrace(`[useMetaList] loadList stale result discarded for ${objectTypeRef.value}`)
        return
      }
      if (result?.data) {
      }

      // [FIX 2026-06-08] 403 权限不足：静默处理，不刷控制台错误
      if (!result.success && result.httpStatus === 403) {
        permissionDenied.value = true
        data.value = []
        pagination.total = 0
        actionAvailability.value = null
        return
      }

      if (result.success) {
        let rawData = result.data
        
        if (rawData && rawData.items && Array.isArray(rawData.items)) {
          data.value = rawData.items
          pagination.total = rawData.total || rawData.items.length

          // 存储 API 返回的 filters 数组（包含 filter_type 等信息）
          if (rawData.filters && Array.isArray(rawData.filters)) {
            apiFilterConfigs.value = rawData.filters
            // 重新回填 filter_type
            if (metaConfig.value) {
              ctx.display._backfillColumnFilterType(metaConfig.value.list || metaConfig.value)
            }
          }
        } else if (Array.isArray(rawData)) {
          data.value = rawData
          pagination.total = rawData.length
        } else {
          data.value = []
          pagination.total = 0
          console.warn('[useMetaList] [WARNING] 无法识别的数据格式:', typeof rawData, rawData ? (Array.isArray(rawData) ? `数组长度${rawData.length}` : Object.keys(rawData).slice(0,5)) : null)
        }

        permissionDenied.value = false


        
        ctx.selection._restoreSelectionState()
        // [B3 2026-11-17] 行级动作可用性优先取列表内联字段；缺失才走 evaluate（旧后端兼容）
        const inlineAvailability = _extractInlineAvailability(data.value)
        if (inlineAvailability) {
          actionAvailability.value = inlineAvailability
          actionEvalFailed.value = false
        } else {
          void ctx.actions.refreshActionAvailability()
        }
      } else {
        console.warn(`[useMetaList] [WARNING] boService.query 返回 success=false:`, result.message || '无消息')
        handleError('加载数据', new Error(result.message || '加载数据失败'), { showMessage: false })
      }
    } catch (error) {
      console.error(`[useMetaList] [X] loadList 异常:`, error)
      handleError('加载数据', error)
      data.value = []
      actionAvailability.value = null
    } finally {
      loading.value = false
    }
  }


  /**
   * 获取带筛选条件的总数（用于导出弹窗）
   * 使用当前列表的筛选条件，获取符合条件的数据总数
   */
  async function loadTotalCount() {
    try {
      const params = _buildQueryParams({
        page: 1,
        page_size: 1
      })
      
      const result = await boService.query(objectTypeRef.value, params)
      
      if (result.success) {
        const rawData = result.data
        if (rawData && rawData.total !== undefined) {
          filteredTotalCount.value = rawData.total
        } else if (Array.isArray(rawData)) {
          filteredTotalCount.value = rawData.length
        }
      }
    } catch (error) {
      console.error(`[useMetaList] 获取总数失败 (${objectTypeRef.value}):`, error)
    }
  }


  /**
   * 处理过滤器变更
   * @param {Object} values - 新的过滤器值
   */
  function handleFilter(values) {
    filterValues.value = { ...values }
    pagination.current = 1  // 重置到第一页
    loadList()
  }


  /**
   * 处理搜索（快捷方法）
   */
  function handleSearch() {
    handleFilter(filterValues.value)
  }


  /**
   * 处理排序变更
   * @param {Object} sort - 排序信息 { prop, order }
   */
  function handleSortChange(sort) {
    // [FIX 2026-06-08] 排序变更时重置到第 1 页
    sortInfo.value = sort
    pagination.current = 1
    loadList()
  }


  /**
   * 处理页码变更
   * @param {Number} page - 新页码
   */
  function handlePageChange(page) {
    pagination.current = page
    loadList()
  }


  /**
   * 处理每页条数变更
   * @param {Number} size - 新的每页条数
   */
  function handlePageSizeChange(size) {
    pagination.pageSize = size
    pagination.current = 1
    loadList()
  }

  
  /**
   * 设置上下文过滤条件（如父级 enum_type_id）
   * 这些条件在重置时会被保留
   * @param {Object} context - 上下文过滤条件
   */
  function setContextFilters(context = {}) {
    Object.keys(contextFilters.value).forEach(key => {
      if (!(key in context)) {
        delete filterValues.value[key]
      }
    })
    contextFilters.value = { ...context }
    Object.entries(context).forEach(([key, value]) => {
      if (!isVueInternalProp(key) && value !== undefined && value !== null && value !== '') {
        filterValues.value[key] = value
      }
    })
  }

  
  /**
   * 重置所有过滤条件和排序（保留默认值，如父级上下文 enum_type_id）
   */
  function resetFilters() {
    // 重置用户修改的过滤条件，但保留默认值和上下文过滤条件
    const defaults = {}
    filterFields.value.forEach(field => {
      if (field.defaultValue !== undefined && field.defaultValue !== '') {
        defaults[field.key] = field.defaultValue
      }
    })
    // 合并上下文过滤条件（如父级 enum_type_id）
    Object.assign(defaults, contextFilters.value)
    filterValues.value = defaults
    headerFilterValues.value = {}  // 重置表头过滤
    sortInfo.value = { prop: null, order: null }
    pagination.current = 1
    loadList()
  }

  
  /**
   * 处理表头过滤变更
   * @param {string} field - 字段键名
   * @param {*} value - 过滤值
   */
  function handleHeaderFilter(field, value) {
    if (value === null || value === undefined || value === '') {
      delete headerFilterValues.value[field]
    } else {
      headerFilterValues.value[field] = value
    }
    pagination.current = 1  // 重置到第一页
    loadList()
  }

  
  /**
   * 重置特定字段的表头过滤
   * @param {string} field - 字段键名
   */
  function resetHeaderFilter(field) {
    delete headerFilterValues.value[field]
    loadList()
  }


  /**
   * 刷新当前列表（保持当前页和过滤条件）
   */
  async function refresh() {
    // [FIX 2026-09-04] refresh 是用户主动点击, 但每次都 console.log ~8 条/会话刷屏.
    //   改为 _dbgLog (debug 模式可看, 产线静默).
    _dbgLog(`[useMetaList] refresh: objectType=${objectTypeRef.value}`)
    boService.clearCache(objectTypeRef.value)
    await loadList()
  }


  /**
   * 转换过滤器为 el-form-item 格式
   * @private
   * @param {Array} yamlFilters - YAML 定义的过滤器
   * @returns {Array} FilterBar fields 配置
   */
  function _transformFilters(yamlFilters) {
    const result = transformFilters(yamlFilters, metaConfig.value)
    return result
  }


  /**
   * 初始化默认过滤器值
   * @private
   */
  function _initDefaultFilterValues() {
    const defaults = getDefaultFilterValues(filterFields.value)
    if (Object.keys(defaults).length > 0) {
      filterValues.value = defaults
    }
  }


  /**
   * 添加导出过滤条件到参数对象（后端期望数组格式）
   * @private
   * @param {Object} params - 参数字典
   * @param {string} key - 字段键名
   * @param {*} value - 字段值
   */
  function _addExportFilterParam(params, key, value) {
    _addExportFilterParamSvc(params, key, value, columns.value, filterFields.value, _formatDate)
  }


  /**
   * 添加过滤条件到参数对象
   * @private
   * @param {Object} params - 参数字典
   * @param {string} key - 字段键名
   * @param {*} value - 字段值
   */
  function isVueInternalProp(key) {
    return isInternalProp(key)
  }


  function _addFilterParam(params, key, value) {
    addFilterParam(params, key, value, columns.value, filterFields.value, config)
  }

  
  /**
   * 获取默认排序规则
   * @private
   * @returns {string|null} eg "-updated_at"
   */
  function _getDefaultOrdering() {
    return _getDefaultOrderingSvc(metaConfig.value)
  }

  
  /**
   * 构建查询参数
   * @private
   * @returns {Object} API 请求参数
   */
  function _buildQueryParams(extraParams = {}) {
    const params = buildFilterQueryParams({
      page: pagination.current,
      pageSize: pagination.pageSize,
      keyword: keyword.value,
      filterValues: filterValues.value,
      headerFilterValues: headerFilterValues.value,
      columns: columns.value,
      filterFields: filterFields.value,
      sortProp: sortInfo.value.prop,
      sortOrder: sortInfo.value.order,
      defaultOrdering: _getDefaultOrdering(),
      extraParams,
      debug: config.debug
    })

    if (config.excludeIds && config.excludeIds.length > 0) {
      params.exclude_ids = config.excludeIds.join(',')
    }

    return params
  }

  
  /**
   * 格式化日期为 YYYY-MM-DD HH:mm:ss 格式
   * @private
   * @param {Date|string} date - 日期
   * @param {boolean} isEndTime - 是否是结束时间（自动设置为 23:59:59）
   * @returns {string} 格式化后的日期字符串
   */
  function _formatDate(date, isEndTime = false) {
    if (!date) return ''
    const d = new Date(date)
    if (isNaN(d.getTime())) return ''
    
    if (isEndTime) {
      d.setHours(23, 59, 59, 999)
    } else {
      d.setHours(0, 0, 0, 0)
    }
    
    return formatDate(d, 'YYYY-MM-DD HH:mm:ss')
  }

  return {
    init,
    loadList,
    loadTotalCount,
    handleFilter,
    handleSearch,
    handleSortChange,
    handlePageChange,
    handlePageSizeChange,
    setContextFilters,
    resetFilters,
    handleHeaderFilter,
    resetHeaderFilter,
    refresh,
    _transformFilters,
    _initDefaultFilterValues,
    _addExportFilterParam,
    isVueInternalProp,
    _addFilterParam,
    _getDefaultOrdering,
    _buildQueryParams,
    _formatDate
  }
}
