/**
 * useMetaList - 元数据驱动的动态列表 Composable (Element Plus 版)
 * 
 * 设计理念：
 * - 参考 Salesforce Lightning Data Service (LDS) 模式
 * - 完全复用 Element Plus 组件（el-table, el-form, el-pagination）
 * - 支持元数据驱动 + 自定义插槽的混合模式
 * 
 * 使用方式：
 * ```javascript
 * const { columns, filters, actions, data, loading, pagination,
 *         loadList, handleAction } = useMetaList('user', { mode: 'element-plus' })
 * ```
 */

import { ref, reactive, computed, onMounted, onUnmounted, watch, nextTick, shallowRef, unref, isRef, inject, getCurrentInstance } from 'vue'
import { evaluateCondition } from '@/utils/safeExpression'
import { ElMessage, ElMessageBox } from 'element-plus'
import * as ElementPlus from 'element-plus'
import { boService } from '@/services/meta/boService'
import { metaService } from '@/services/meta/metaService'
import { dateFormatService } from '@/services/platform/DateFormatService'
import { useFieldPolicy } from '../useFieldPolicy'
import { suggestKeyTemplateCode as _suggestKeyTemplateCodeSvc } from '@/services/meta/keyTemplateService'
import { saveAllDrafts as _saveAllDraftsSvc, getDraftCreates as _getDraftCreatesSvc } from '@/services/meta/draftPersistService'
import { useBoAction } from '@/composables/useBoAction'
import { t as i18nT } from '@/i18n'
// [DBG 2026-09-04] 产线 console 噪音治理: window 探测 useDebugMode 注册的 __archPage.debug,
//   仅 ?mode=debug 时输出. useMetaList 是高频调用 composable, 之前 refresh × 8 + stale × 7/会话
//   刷屏. 产线静默, 排查者调 window.__consoleBuffer.getLogs() 即可取全量.
// [P0-4 2026-07-25] 接入 authStore.hasPermission, 替代 _checkPermission 占位实现
import { useAuthStore } from '@/stores/authStore'
import { can } from '@/services/domain/P02/permissionService'
import {
  isInternalProp,
  transformFilters,
  backfillColumnFilterType,
  getDefaultFilterValues,
  addFilterParam,
  buildFilterQueryParams,
  mergeFilters,
  addExportFilterParam as _addExportFilterParamSvc
} from '@/services/meta/filterService'
import {
  transformColumns as _transformColumnsSvc,
  inferColumnPriority as _inferColumnPrioritySvc,
  transformActions as _transformActionsSvc,
  inferActionPosition as _inferActionPositionSvc,
  mapVariant as _mapVariantSvc,
  inferColumnWidth as _inferColumnWidthSvc,
  fixDatetimeColumns as _fixDatetimeColumnsSvc,
  enrichColumnsWithFieldMeta as _enrichColumnsWithFieldMetaSvc,
  getDefaultOrdering as _getDefaultOrderingSvc,
  filterRowActions as _filterRowActionsSvc,
  inferFieldEditConfig as _inferFieldEditConfigSvc
} from '@/services/meta/metaTransformService'
// [M0 2026-11-16] 声明式条件可见性（列/动作）——未声明时恒为 true，行为不变
import { isVisible as _isVisibleSvc, isActionVisible as _isActionVisibleSvc, buildFetcher } from '@/services/meta/metaResourceService'

import { handleError, _extractInlineAvailability, _dbgLog, _dbgTrace } from './utils.js'
import { createListQuery } from './useListQuery.js'
import { createListSelection } from './useListSelection.js'
import { createListActions } from './useListActions.js'
import { createListDisplay } from './useListDisplay.js'
import { createListPreferences } from './useListPreferences.js'

export { formatDate, truncateText, getStatusTagType } from './utils.js'
export default useMetaList
export function useMetaList(objectTypeOrRef, options = {}) {
  // [NFR-001] 向后兼容：支持 string | Ref<string> | ComputedRef<string>
  // 传入 string 时包装为 shallowRef（行为等价于旧版，值不会随 props 变化）
  // 传入 Ref/ComputedRef 时直接使用（响应 objectType 变化）
  const objectTypeRef = isRef(objectTypeOrRef)
    ? objectTypeOrRef
    : shallowRef(objectTypeOrRef)

  // [P0-4 2026-07-25] 接入 authStore 权限检查 (替代 _checkPermission 占位实现)
  //   - 必须在 setup 函数内调用 useAuthStore()
  //   - 失败时降级为 false (无权限) 以保证安全
  let _authStore = null
  try {
    _authStore = useAuthStore()
  } catch (_e) {
    // [B1-2 2026-11-13] fail-closed: 无 authStore 时不再默认放行
    console.error('[useMetaList] useAuthStore() 调用失败, 权限检查 fail-closed:', _e?.message)
  }

  // [NFR-004] 请求竞态安全：版本号保护
  const runtime = { initVersion: 0, loadVersion: 0 }
  // [FIX] useBoAction 是工厂函数（导出的是函数本身，不是 {callPost} 对象），
  //   必须先调用 useBoAction() 才能拿到 callPost。
  //   之前 `const { callPost } = await import('@/composables/useBoAction')`
  //   是错的 —— import() 返回的是模块对象 { useBoAction, default }，
  //   解构出 callPost === undefined，传给 service 后报
  //   `callPost is not a function`。
  //   useBoAction 只依赖 httpClient + authStore，与 useMetaList 无循环依赖，
  //   故可在 setup 上下文直接静态 import + 顶层调用。
  //
  // [v3 决策 2026-06-13] 验证: useBoAction() 是纯函数工厂 (无 setup 副作用，
  //   无 watch/computed，无 onMounted)，N 个 MetaListPage 实例的工厂调用
  //   **无性能成本**。FR-018 惰性化不适用 (昨晚 spec 假设错误)。
  //   真正的前置应是 useFieldPolicy.autoLoad() 集成 (见下)。
  const { callPost } = useBoAction()

  // [OM-UI-P0 2026-12-19] 视图上下文（MOMP 新视图模式注入；旧页面无 provider → null 零影响）
  //   组件外（单测直接调用 composable）跳过 inject，避免 Vue 告警
  const hubViewContext = getCurrentInstance() ? inject('hubViewContext', null) : null

  // ======== 配置项 ========
  const config = {
    mode: options.mode || 'element-plus',  // 'element-plus' | 'custom'
    autoLoad: options.autoLoad !== false,   // 是否自动加载数据
    pageSize: options.pageSize || 20,
    pageSizes: options.pageSizes || null,   // 覆盖分页 size 选项列表
    debug: options.debug || false,
    // [FR-001] 初始过滤器：在 onMounted/init 之前设置，确保首次 loadList 带上 version_id 等
    initialFilters: options.initialFilters || null,
    // 过滤器显示模式：
    // - 'hover': SAP风格，鼠标悬停时显示（默认）
    // - 'always': 始终显示
    // - 'manual': 手动控制（需要用户点击按钮显示）
    filterDisplayMode: options.filterDisplayMode || 'hover',
    // 行可维护性：'locked' | 'extensible' | 'fullEditable' | null
    rowMutability: options.rowMutability || null,
    // 自定义数据获取器 (params) => Promise<{success, data}>
    fetcher: options.fetcher || null,
    // compact mode: 'page' | 'embedded' | 'dialog'
    displayMode: options.displayMode || 'page',
    // 列定义覆盖（embedded/dialog 生效，传入后跳过 metaService）
    // [FIX 2026-10-23] 原为 `options.columnsOverride || null`。但 JS 中 `[]` 是 truthy，
    // 上游若传了空数组（如 value_help 的 display_columns 写错键名被解析成 []），
    // 会被当成"有列定义"而覆盖掉元数据列 ⇒ 表格渲染 0 列，只剩 selection 复选框。
    // 改为按长度判断，空数组归一化成 null，语义才是"调用方未提供列定义"。
    columnsOverride: (options.columnsOverride?.length ? options.columnsOverride : null),
    // [FIX 2026-06-14] 排除的列 key 列表（page 模式生效，传入后从 meta columns 过滤掉指定 key）
    // 适用场景: 子对象页的 children 列表 (如 product → version) 隐藏冗余的父对象列 (product_name 等)
    excludeColumnKeys: options.excludeColumnKeys || [],
    // 排除的ID列表（dialog 生效）
    excludeIds: options.excludeIds || [],
    // 行唯一键
    rowKey: options.rowKey || 'id',
    // 自定义行操作按钮（embedded/dialog 生效）
    rowActionsOverride: options.rowActionsOverride || null,
    // 追加行操作按钮（与内置动作合并，不覆盖，embedded/dialog 生效）
    extraRowActions: options.extraRowActions || null,
    // 自定义工具栏操作按钮（embedded/dialog 生效）
    toolbarActionsOverride: options.toolbarActionsOverride || null,
    // [M0 2026-11-16] 视图变体名（YAML variants）；空 = 基础视图，行为不变
    viewName: options.viewName || null,
    // 自定义批量操作按钮（embedded/dialog 生效）
    batchActionsOverride: options.batchActionsOverride || null
  }

  // ======== 响应式状态 ========
  
  /** 元数据原始配置 */
  const metaConfig = ref(null)

  /**
   * [N3c-2 2026-12-14] 当前视图名（运行期可写，默认沿用 options.viewName）。
   * 与 config.viewName 的区别：config 是构建期快照，viewName 供「角色视图」下拉切换使用。
   */
  const viewName = ref(config.viewName)

  /**
   * [N3c-2 2026-12-14] 角色视图索引（原样透出 ui-meta 的 meta.variant_access）。
   * 未声明 ⇒ 空数组 ⇒ 工具栏不出现「角色视图」入口，行为与历史一致。
   */
  const roleViews = computed(() => {
    const access = metaConfig.value?.meta?.variant_access
    if (!access || typeof access !== 'object') return []
    return Object.entries(access)
      .filter(([, cfg]) => cfg && typeof cfg === 'object')
      .map(([name, cfg]) => ({ name, roles: cfg.roles || [], priority: cfg.priority }))
  })
  
  /** 列定义（Element Plus el-table-column 格式） */
  const columns = ref([])
  
  /** 过滤器定义（el-form-item 格式） */
  const filterFields = ref([])

  /** API 返回的 filters 数组（包含 filter_type 等信息） */
  const apiFilterConfigs = ref([])
  
  /** 可见的过滤器字段（过滤掉 defaultVisible=false 的字段） */
  const visibleFilterFields = computed(() =>
    filterFields.value.filter(field => field.defaultVisible !== false)
  )

  // [FIX 2026-06-08] 权限不足标记：用于页面显示"无权限"提示而非空数据
  const permissionDenied = ref(false)
  
  /** 工具栏操作按钮 */
  const toolbarActions = ref([])
  
  /** 工具栏右侧操作按钮 */
  const toolbarRightActions = ref([])
  
  /** 行级操作按钮 */
  const rowActions = ref([])
  
  /** 批量操作配置 */
  const batchActions = ref([])
  
  /** 导出字段配置 */
  const exportFields = ref([])
  
  /** 导入选项配置 */
  const importOptions = ref({})
  
  /** 列表数据 */
  // [M2 PR-2.1] data 列表可能包含 1000+ 行，整个 set 替换 (data.value = ...) 而非 push/splice
  //   改 shallowRef 避免深度代理，v-for 直接消费 data.value 不受影响
  const data = shallowRef([])

  /**
   * [B1-2 2026-11-13] 行级动作可用性（后端 `actions/evaluate` 批量结果）
   * 结构: { [rowId]: { [actionId]: { enabled, reason, required_permission } } }
   * 后端不可用时为 null → 行级动作按 fail-closed 处理。
   */
  const actionAvailability = shallowRef(null)
  // [B1-2 2026-11-13] 批量判定整体失败标记：失败时不得回退本地判定（fail-closed）
  const actionEvalFailed = shallowRef(false)
  
  /** 加载状态 */
  const loading = ref(false)
  
  /** 分页信息 */
  const pagination = reactive({
    current: 1,
    pageSize: config.pageSize,
    total: 0
  })
  
  /** 带筛选条件的总数（用于导出弹窗显示"全部数据"条数） */
  const filteredTotalCount = ref(0)
  
  /** 排序信息 */
  const sortInfo = ref({
    prop: null,
    order: null  // 'ascending' | 'descending'
  })
  
  /** 过滤器值 */
  const filterValues = ref({})
  
  /** 上下文过滤条件（如父级 ID enum_type_id），重置时应保留 */
  const contextFilters = ref({})
  
  /** 表头过滤值（列级别的过滤） */
  const headerFilterValues = ref({})
  
  /** 选中的行（用于批量操作） */
  const selectedRows = shallowRef([])
  
  /** 选中的记录ID集合（跨页保留） */
  const selectedIds = ref(new Set())

  /** 是否选择了所有页 */
  const isAllPagesSelected = ref(false)

  // [FR-008 v1] 选区上限：防止跨页累积导致序列化/反序列化慢
  // 业界惯例: Gmail 模式上限 1000, Material UI DataGrid 默认 RowSpanLimit 1000
  // 1000 行足够大多数批量操作 (1000 records × 5 fields ≈ 100KB JSON, 后端 batch_delete 接受)
  const MAX_SELECTION_LIMIT = 1000

  /** 是否触发了选区上限（用于 UI 提示 + 阻止超限 selectAllPages） */
  const selectionLimitHit = ref(false)
  
  /** 导出对话框显示状态 */
  const showExportDialog = ref(false)
  
  /** 导入对话框显示状态 */
  const showImportDialog = ref(false)
  
  /** 搜索字段配置（从元数据获取） */
  const searchFields = ref([])
  
  /** 关键词搜索值 */
  const keyword = ref('')

  // ======== 计算属性 ========
  
  /**
   * 可见的列（过滤掉 visible=false 或 default_visible=false 的列）
   */
  const visibleColumns = computed(() => {
    const filtered = columns.value.filter(col =>
      col.visible !== false && col.default_visible !== false && !col.hidden_in_list
    )

    if (config.displayMode === 'page') {
      return filtered
    }

    const columnsFromProp = !!config.columnsOverride?.length
    if (columnsFromProp) {
      return filtered
    }

    const maxPriority = config.displayMode === 'dialog' ? 'default' : 'default'

    const result = filtered.filter(col => {
      const priority = col.column_priority || _inferColumnPriority(col)
      if (maxPriority === 'default') return priority === 'required' || priority === 'default'
      return priority === 'required'
    })

    return result
  })
  
  /**
   * 总选择数量（跨页）
   */
  const totalSelectedCount = computed(() => {
    if (isAllPagesSelected.value) {
      return pagination.total
    }
    return selectedIds.value.size
  })
  
  /**
   * 当前页选中的数量
   */
  const currentPageSelectedCount = computed(() => {
    return selectedRows.value.length
  })

  /**
   * 默认排序字段（从元数据获取）
   */
  const defaultSort = computed(() => {
    if (!metaConfig.value) return undefined

    const meta = metaConfig.value
    const yamlOrd = meta.listConfig?.defaultOrdering || meta.list?.defaultOrdering || meta.defaultOrdering
    if (yamlOrd) {
      const isDesc = yamlOrd.startsWith('-')
      const prop = isDesc ? yamlOrd.slice(1) : yamlOrd
      const order = isDesc ? 'descending' : 'ascending'
      return { prop, order }
    }

    const defaultSortConfig = meta.list?.defaultSort
    if (defaultSortConfig?.field) {
      return {
        prop: defaultSortConfig.field,
        order: defaultSortConfig.order === 'desc' ? 'descending' : 'ascending'
      }
    }

    return undefined
  })

  /**
   * 分页配置（从元数据获取或使用默认值）
   */
  const paginationConfig = computed(() => {
    const metaPagination = metaConfig.value?.list?.pagination || {}
    return {
      pageSizes: config.pageSizes || metaPagination.pageSizeOptions || [10, 20, 50, 100],
      layout: 'total, sizes, prev, pager, next, jumper',
      background: true
    }
  })

  /**
   * 过滤器显示模式配置（从元数据获取或使用默认值）
   * - 'hover': SAP风格，鼠标悬停时显示过滤器图标（默认）
   * - 'always': 始终显示过滤器图标
   * - 'manual': 手动控制（需要用户点击按钮显示）
   */
  const filterDisplayModeConfig = computed(() => {
    return metaConfig.value?.list?.filterDisplayMode || config.filterDisplayMode || 'hover'
  })

  /**
   * 导出过滤器参数（与列表查询使用相同的格式）
   * 用于导出功能，确保过滤条件与列表一致
   * 
   * 注意：后端期望的格式是 { key: [value] } 数组格式
   */
  const exportFilters = computed(() => {
    const params = {}
    
    // 添加关键词搜索
    if (keyword.value && keyword.value.trim() && searchFields.value.length > 0) {
      params._search = [keyword.value.trim()]
      params._search_fields = [searchFields.value.map(f => f.field).join(',')]
    }
    
    // 添加过滤区域的条件
    Object.keys(filterValues.value)
      .filter(key => !isVueInternalProp(key))
      .forEach(key => {
        _addExportFilterParam(params, key, filterValues.value[key])
      })
    
    // 合并表头过滤条件
    Object.keys(headerFilterValues.value)
      .filter(key => !isVueInternalProp(key))
      .forEach(key => {
        _addExportFilterParam(params, key, headerFilterValues.value[key])
      })
    

    
    return params
  })

  // ======== Inline Edit 状态和方法 ========
  
  /** Inline Edit 配置（从元数据解析） */
  const inlineEditConfig = ref({
    enabled: false,
    mode: 'quick',           // 'quick' | 'direct'
    autoSave: false,
    toolbarPosition: 'bottom'
  })
  
  /** 是否处于编辑模式 */
  const inlineEditMode = ref(false)
  
  /** 编辑中的草稿值 Map<rowId, Object<fieldName, newValue>> */
  const draftValues = ref(new Map())
  
  /** 当前正在编辑的单元格 { rowId, fieldName } */
  const editingCell = ref(null)
  
  /** 当前悬停的单元格 { rowId, fieldName } */
  const hoveredCell = ref(null)
  
  /** 是否有未保存的修改 */
  const hasUnsavedChanges = computed(() => draftValues.value.size > 0)
  
  /** FieldPolicy - 统一字段策略引擎 */
  const {
    autoLoad,         // [DECORATIVE] [NEW] v1.3 / FR-6.1
    editableMap,
    visibleMap,
    immutableMap,
    isEditable: policyIsEditable,
    isNewRowCheck,
    evaluateMutability
  } = useFieldPolicy(metaConfig, columns)

  const navigableAssociations = computed(() => {
    if (!metaConfig.value?.associations) return []
    return metaConfig.value.associations.filter(assoc => {
      const nav = assoc.navigation || {}
      if (nav.enabled === false) return false
      const assocType = assoc.type || ''
      return ['many_to_many', 'composition', 'reverse_many_to_many'].includes(assocType)
    })
  })

  // ======== T15 拆分：子模块装配（函数在各 useListXxx.js，状态仍全部在此创建）========
  // ElNotification 在部分测试 mock 中未导出，运行时安全回退到 ElMessage
  let _elNotification = ElMessage
  try {
    _elNotification = ElementPlus.ElNotification || ElMessage
  } catch (e) {
    _elNotification = ElMessage
  }
  const ctx = {
    metaConfig, columns, filterFields, apiFilterConfigs, visibleFilterFields, permissionDenied,
    viewName,
    toolbarActions, toolbarRightActions, rowActions, batchActions, exportFields, importOptions,
    data, actionAvailability, actionEvalFailed, loading, pagination, filteredTotalCount, sortInfo,
    filterValues, contextFilters, headerFilterValues, selectedRows, selectedIds, isAllPagesSelected,
    MAX_SELECTION_LIMIT, selectionLimitHit, showExportDialog, showImportDialog, searchFields, keyword,
    visibleColumns, totalSelectedCount, currentPageSelectedCount, defaultSort, paginationConfig,
    filterDisplayModeConfig, exportFilters,
    inlineEditConfig, inlineEditMode, draftValues, editingCell, hoveredCell, hasUnsavedChanges,
    navigableAssociations,
    hubViewContext,
    config, objectType: objectTypeRef, runtime, options,
    boService, metaService, dateFormatService, authStore: _authStore, callPost,
    i18nT, ElMessage, ElMessageBox, ElNotification: _elNotification,
    isInternalProp, transformFilters, backfillColumnFilterType, getDefaultFilterValues, addFilterParam,
    buildFilterQueryParams, mergeFilters, _addExportFilterParamSvc,
    _transformColumnsSvc, _inferColumnPrioritySvc, _transformActionsSvc, _inferActionPositionSvc,
    _mapVariantSvc, _inferColumnWidthSvc, _fixDatetimeColumnsSvc, _enrichColumnsWithFieldMetaSvc,
    _getDefaultOrderingSvc, _filterRowActionsSvc, _inferFieldEditConfigSvc,
    _isVisibleSvc, _isActionVisibleSvc, buildFetcher,
    _suggestKeyTemplateCodeSvc, _saveAllDraftsSvc, _getDraftCreatesSvc,
    evaluateCondition, can,
    utils: { handleError, _extractInlineAvailability, _dbgLog, _dbgTrace },
    fieldPolicy: { autoLoad, editableMap, visibleMap, immutableMap, policyIsEditable, isNewRowCheck, evaluateMutability }
  }
  const query = createListQuery(ctx)
  const selection = createListSelection(ctx)
  const actions = createListActions(ctx)
  const display = createListDisplay(ctx)
  const preferences = createListPreferences(ctx)
  Object.assign(ctx, { query, selection, actions, display, preferences })
  const {
    init, loadList, loadTotalCount, handleFilter, handleSearch, handleSortChange, handlePageChange, handlePageSizeChange,
    setContextFilters, resetFilters, handleHeaderFilter, resetHeaderFilter, refresh, _transformFilters, _initDefaultFilterValues, _addExportFilterParam,
    isVueInternalProp, _addFilterParam, _getDefaultOrdering, _buildQueryParams, _formatDate, handleSelectionChange, selectAllCurrentPage, selectAllPages,
    clearAllSelection, _restoreSelectionState, handleAction, handleToolbarAction, handleBatchAction, handleBatchDelete, handleBatchExport, handleBatchImport,
    handleExportSuccess, handleImportSuccess, getRowActions, refreshActionAvailability, _showConfirm, _checkPermission, _evaluateCondition, emitActionEvent,
    _loadMetaConfig, _setViewName, _transformMetaToComponentFormat, _transformColumns, _inferColumnPriority, _transformActions, _inferActionPosition, _mapVariant, _backfillColumnFilterType,
    _applyExcludeColumnKeys, _fixDatetimeColumns, _enrichColumnsWithFieldMeta, _inferColumnWidth, isCellEditable, _parseInlineEditConfig, enableInlineEdit, addNewRow,
    _suggestKeyTemplateCode, disableInlineEdit, startEditCell, finishEditCell, updateDraftValue, cancelCellEdit, removeNewRow, cancelInlineEdit,
    getDraftCreates, saveDraftValues, getFieldEditConfig, getCellValue, isEditing, isHovered, setHoveredCell, clearHoveredCell,
    getNavigableAssociations, batchGetAssociationCounts,
  } = { ...query, ...selection, ...actions, ...display, ...preferences }

  // ======== 自动初始化 ========
  onMounted(() => {
    // [FR-001] 在 init 之前设置 initialFilters，确保首次 loadList 带上 version_id 等
    if (config.initialFilters && Object.keys(config.initialFilters).length > 0) {
      contextFilters.value = { ...config.initialFilters }
    }
    init()
  })

  onUnmounted(() => {
    selectedIds.value = new Set()
    selectedRows.value = []
    headerFilterValues.value = {}
    filterValues.value = {}
    contextFilters.value = {}
    draftValues.value = new Map()
  })

  // [FR-003] watch objectType 变化：响应式重新初始化
  // [NFR-004] 竞态安全：版本号保护
  // [NFR-008] 防闪烁：延迟清空 data，先设 loading
  watch(objectTypeRef, async (newType, oldType) => {
    if (newType === oldType) return
    const version = ++runtime.initVersion
    console.log(`[useMetaList] objectType changed: ${oldType} → ${newType} (v${version})`)

    // [NFR-008] 先设 loading，清空 data 和 columns 避免旧数据错位
    loading.value = true
    data.value = []
    columns.value = []

    // 清空筛选/选中/排序等状态（这些不影响视觉闪烁）
    selectedIds.value = new Set()
    selectedRows.value = []
    filterValues.value = {}
    headerFilterValues.value = {}
    sortInfo.value = { prop: null, order: null }
    keyword.value = ''
    pagination.current = 1
    pagination.total = 0

    // 重新初始化（init 内部会在 loadList 成功后更新 data 和 loading）
    await init()

    // [NFR-004] 竞态检查：如果 init 期间 objectType 又变了，丢弃本次结果
    if (version !== runtime.initVersion) {
      console.warn(`[useMetaList] objectType stale result discarded: expected v${runtime.initVersion}, got v${version}`)
    }
  })

  // ======== 返回公共接口 =======
  
  return {
    // 元数据和配置
    metaConfig,
    objectType: objectTypeRef,  // [FR-003] 暴露 ref（自动 unwrap，向后兼容）
    // [N3c-2 2026-12-14] 视图切换：roleViews 未声明时为空数组；setViewName 只重载元数据
    viewName,
    roleViews,
    setViewName: _setViewName,
    config,
    
    // 列表相关
    columns,
    visibleColumns,
    data,
    loading,
    selectedRows,
    selectedIds,
    isAllPagesSelected,
    // [FR-008 v1] 选区上限
    selectionLimitHit,
    MAX_SELECTION_LIMIT,
    totalSelectedCount,
    currentPageSelectedCount,
    
    // 导入导出对话框状态
    showExportDialog,
    showImportDialog,
    
    // 过滤器相关
    filterFields,
    visibleFilterFields,
    filterValues,
    headerFilterValues,
    contextFilters,
    setContextFilters,
    apiFilterConfigs,
    
    // 搜索相关（单一事实原则：从元数据获取）
    searchFields,
    keyword,
    
    // 导出过滤器参数（与列表查询使用相同的格式）
    exportFilters,
    
    // 操作按钮
    toolbarActions,
    toolbarRightActions,
    rowActions,
    batchActions,
    exportFields,
    importOptions,
    
    // 分页和排序
    pagination,
    paginationConfig,
    sortInfo,
    defaultSort,
    filteredTotalCount,

    // [FIX 2026-06-08] 权限不足标记
    permissionDenied,
    
    // 过滤器显示模式
    filterDisplayModeConfig,
    
    // 行选择配置
    selectionConfig: computed(() => {
      if (config.displayMode === 'dialog') {
        return { enabled: true, mode: 'multiple' }
      }
      if (config.displayMode === 'embedded') {
        const hasBatchOrRowActions = rowActions.value.length > 0 || batchActions.value.length > 0
        const metaSelectable = metaConfig.value?.list?.selectable || metaConfig.value?.list?.selection?.enabled
        return { enabled: hasBatchOrRowActions || !!metaSelectable, mode: 'multiple' }
      }
      const metaSelectable = metaConfig.value?.list?.selectable || metaConfig.value?.list?.selection?.enabled
      return {
        enabled: rowActions.value.length > 0 || batchActions.value.length > 0 || !!metaSelectable,
        mode: metaConfig.value?.list?.selection?.mode || 'multiple'
      }
    }),
    
    // 核心方法
    init,
    loadList,
    refresh,
    handleAction,
    handleToolbarAction,
    handleBatchAction,
    handleFilter,
    handleSearch,
    handleSortChange,
    handlePageChange,
    handlePageSizeChange,
    handleSelectionChange,
    handleHeaderFilter,
    resetHeaderFilter,
    resetFilters,
    getRowActions,
    
    // 批量操作方法
    handleBatchDelete,
    handleBatchExport,
    handleBatchImport,
    
    // 导入导出成功处理
    handleExportSuccess,
    handleImportSuccess,
    
    // 跨页选择方法
    selectAllCurrentPage,
    selectAllPages,
    clearAllSelection,
    
    // Inline Edit 相关
    inlineEditConfig,
    inlineEditMode,
    draftValues,
    editingCell,
    hoveredCell,
    hasUnsavedChanges,
    
    // Inline Edit 方法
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
    batchGetAssociationCounts
  }
}
