import { ref, computed, watch, nextTick, onMounted, onUnmounted, onActivated, inject } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useMetaList } from '@/composables/useMetaList'
import { useListPreferences, applyColumnOrder, filterHiddenColumns, resolvePageSize } from '@/composables/useListPreferences'
import { useAssociationNavigation } from '@/composables/useAssociationNavigation'
import { useMenuPermissions } from '@/composables/useMenuPermissions'
import { useCrudMessage } from '@/composables/useCrudMessage'
import { objectTypeService } from '@/services/meta/objectTypeService'
import { metaService } from '@/services/meta/metaService'
import { LIST_VIEW_MODES } from '@/services/meta/listViewService'
import { getIconComponent, getActionIcon } from './metaListIcons'
import { useMetaListInteractions } from './useMetaListInteractions'
import { useMetaListColumns } from './useMetaListColumns'
import { useListViewPresets, useViewPresetActions } from './useListViewPresets'

/**
 * [T14 拆分] MetaListPage 页面级状态机（组合式函数）。
 * 纯搬移自 MetaListPage.vue 的 <script setup>，对外仍由组件 defineProps /
 * defineEmits / defineExpose 维持原有契约。
 */
export function useMetaListPage (props, emit, { useListActionStore }) {

const router = useRouter()
const route = useRoute()
const message = useCrudMessage()
const { objectTypeRouteMap, loadMenuPermissions: loadPermissions } = useMenuPermissions()
const tableRef = ref(null)
const coordinator = inject('refreshCoordinator', null)
// [FIX 2026-06-11] 点击循环状态: 0=无排序, 1=升序, 2=降序
// 单独维护避免依赖 Element Plus 内部状态 (自定义 sortable 时不可靠)
const sortClickCycle = ref(new Map())

/**
 * [N3c-3 2026-12-14 / D14-09 2026-12-15] 深链读取：URL `?variant=` 作为首屏角色视图名。
 * - `?view=` 专属呈现模式（table/board/calendar），不再承载角色视图名；
 * - 旧链接 `?view=<角色变体名>` 保留一次性兼容（值不是呈现模式时按变体读取）；
 * - 仅整页列表（page 模式）读取，embedded / dialog 复用不受地址栏影响；
 * - `props.viewName` 显式传入时 prop 优先，URL 不参与；
 * - 只取一次快照、不做 watch：运行期切换由 applyRoleView 写回，避免反向触发重载。
 */
function _readRouteVariant() {
  try {
    const variantRaw = route?.query?.variant
    const variant = Array.isArray(variantRaw) ? variantRaw[0] : variantRaw
    if (typeof variant === 'string' && variant.trim()) {
      return { name: variant.trim(), key: 'variant' }
    }
    const legacyRaw = route?.query?.view
    const legacy = Array.isArray(legacyRaw) ? legacyRaw[0] : legacyRaw
    if (typeof legacy === 'string' && legacy.trim()) {
      const name = legacy.trim()
      if (!LIST_VIEW_MODES.includes(name)) return { name, key: 'view' }
    }
    return null
  } catch (e) {
    return null
  }
}
const routeVariant = props.displayMode === 'page' ? _readRouteVariant() : null
const routeViewName = routeVariant?.name || null
const routeViewKey = routeVariant?.key || null
const initialViewName = props.viewName || routeViewName


const metaList = useMetaList(computed(() => props.objectType), {
  mode: 'element-plus',
  autoLoad: props.options.autoLoad !== false,
  pageSize: props.options.pageSize || 20,
  pageSizes: props.options.pageSizes || null,
  debug: props.options.debug || false,
  rowMutability: props.rowMutability,
  displayMode: props.displayMode,
  columnsOverride: props.columnsOverride,
  excludeColumnKeys: props.excludeColumnKeys,
  excludeIds: props.excludeIds,
  rowKey: props.rowKey,
  rowActionsOverride: props.rowActionsOverride,
  extraRowActions: props.extraRowActions,
  toolbarActionsOverride: props.toolbarActionsOverride,
  batchActionsOverride: props.batchActionsOverride,
  viewName: initialViewName,
  fetcher: props.options.fetcher,
  inlineEdit: props.options.inlineEdit,
  initialFilters: props.initialFilters
})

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
  // Inline Edit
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
  // [N3c-2 2026-12-14] 视图切换
  viewName,
  roleViews,
  setViewName
} = metaList

/* [N3c-3 2026-12-14] 失效深链自愈：URL 带的视图未被后端采用（`meta.effective_view` 回落 default）
 * 时从地址栏移除 `view`，避免「链接看着是排障视图、实际展示基础视图」。
 * 只处理来自 URL 的视图名；`props.viewName` 显式传入时不动地址栏。 */
watch(
  () => metaConfig.value?.meta?.effective_view,
  (effective) => {
    if (!routeViewName) return
    if (typeof effective !== 'string' || !effective || effective === routeViewName) return
    const query = { ...(router?.currentRoute?.value?.query || {}) }
    if (!routeViewKey || query[routeViewKey] !== routeViewName) return
    delete query[routeViewKey]
    try {
      router?.replace?.({ query })
    } catch (e) {
      // URL 清理失败不影响已加载的数据
    }
  }
)

/* ==========================================================================
   [M3 2026-11-16] 列表个性化（spec §4.10）
   - 仅整页列表启用：embedded / dialog 复用同一 object_type，读写会互相污染
   - 恢复时机：metaConfig.schema_version 可用后一次；恢复值影响查询时补一次 loadList
   ========================================================================== */
const listPreferences = useListPreferences({
  objectType: computed(() => props.objectType),
  schemaVersion: computed(() => metaConfig.value?.schema_version),
  enabled: computed(() => props.displayMode === 'page')
})

const isPreferencesEnabled = computed(() => listPreferences.storageKey.value !== '')
const orderedColumns = computed(() =>
  applyColumnOrder(visibleColumns.value, listPreferences.prefs.value.columnOrder)
)
const preferredColumns = computed(() =>
  filterHiddenColumns(orderedColumns.value, listPreferences.prefs.value.hidden)
)
const hiddenColumnSet = computed(() => new Set(listPreferences.prefs.value.hidden))

let restoredStorageKey = ''
watch(
  () => listPreferences.storageKey.value,
  (key) => {
    if (!key || key === restoredStorageKey) return
    restoredStorageKey = key
    const restored = listPreferences.load()
    if (!restored) return

    let needsReload = false
    const nextPageSize = resolvePageSize(
      restored.pageSize,
      paginationConfig.value?.pageSizes,
      pagination.pageSize
    )
    if (nextPageSize !== pagination.pageSize) {
      pagination.pageSize = nextPageSize
      pagination.current = 1
      needsReload = true
    }
    if (Object.keys(restored.filters.panel).length > 0) {
      filterValues.value = { ...filterValues.value, ...restored.filters.panel }
      needsReload = true
    }
    if (Object.keys(restored.filters.header).length > 0) {
      headerFilterValues.value = { ...headerFilterValues.value, ...restored.filters.header }
      needsReload = true
    }
    if (needsReload && props.options.autoLoad !== false) loadList()
  },
  { immediate: true }
)

watch(
  () => pagination.pageSize,
  (size) => {
    if (!isPreferencesEnabled.value || !Number.isInteger(size) || size <= 0) return
    listPreferences.setPageSize(size)
  }
)

watch(
  [filterValues, headerFilterValues],
  () => {
    if (!isPreferencesEnabled.value) return
    listPreferences.setFilters({
      panel: filterValues.value || {},
      header: headerFilterValues.value || {}
    })
  },
  { deep: true }
)

// 内置批量动作 + 父组件注入的外部动作（如单据流派生）
const visibleBatchActions = computed(() => [
  ...(batchActions.value || []),
  ...(props.extraBatchActions || []),
])


if (props.objectType === 'user') {
  console.log(`[MetaListPage] [DECORATIVE] useMetaList for user called, options=`, JSON.stringify(props.options), `displayMode=${props.displayMode}, externalEditing=${props.externalEditing}`)
}

function onTableSelectionChange(rows) {
  handleSelectionChange(rows)
  emit('selection-change', rows)
}

const {
  navigationSource,
  parseNavigationParams,
  navigateToAssociation,
  navigateBack,
  isNavigationTarget,
  getNavigationFilterParam
} = useAssociationNavigation()

const isNavTarget = computed(() => isNavigationTarget())

const navSourceInfo = computed(() => {
  if (!navigationSource.value) return null
  return {
    sourceType: navigationSource.value.sourceType,
    sourceIds: navigationSource.value.sourceIds,
    sourceNames: navigationSource.value.sourceNames,
    associationName: navigationSource.value.associationName,
    associationLabel: navigationSource.value.associationName
  }
})

async function onAssociationNavigate(association) {
  if (selectedIds.value.size === 0) return
  await navigateToAssociation(association, selectedIds.value, props.objectType, {
    filterValues: filterValues.value,
    sortInfo: sortInfo.value,
    pagination: { current: pagination.current, pageSize: pagination.pageSize }
  })
}

function onNavigateBack() {
  navigateBack()
}

const hasDetailConfig = computed(() => {
  return !!metaConfig.value?.detail
})

const enableDetailPage = computed(() => {
  if (isCompactMode.value) return false
  return props.enableDetail
})

/* [2026-10-20] 无业务键列对象的兜底详情入口。
   背景：详情抽屉的唯一入口原先挂在业务键列上（表格 bk-link / 移动卡片标题）；对
   party_relation 这类"薄关系"对象（F2 §10 D6：无 name/code ⇒ 全部列 business_key=false），
   列表里没有任何可点进详情的列，抽屉内的「编辑」按钮因此永远到不了
   （用户报障"第三个 tab 没有看到可编辑"）。
   处置：无业务键列时补一个固定的行尾「详情」链接列，并让移动端卡片标题一律可点。
   有业务键列的对象行为完全不变。
   注意：不可用 `semantics.business_key` 来"造"入口 —— 该标记同时驱动
   action_executor._validate_business_key_uniqueness，会误加唯一约束。 */
const hasBusinessKeyColumn = computed(() =>
  preferredColumns.value.some(c => isBusinessKeyColumn(c))
)

const showDetailEntryColumn = computed(() =>
  enableDetailPage.value &&
  !inlineEditConfig?.enabled &&
  !hasBusinessKeyColumn.value &&
  preferredColumns.value.length > 0
)

const cardTitleOpensDetail = computed(() =>
  enableDetailPage.value &&
  (isBusinessKeyColumn(cardPrimaryColumn.value) || !hasBusinessKeyColumn.value)
)

const importContext = computed(() => ({
  version_id: contextFilters.value?.version_id || null,
  product_id: contextFilters.value?.product_id || null
}))

// 合并过滤上下文：contextFilters (version_id/product_id from MultiObjectManagementPage)
// + 当前列表的 filterValues + 已设的 headerFilterValues
// 作为 value_help 的 parameter_bindings 输入 (例如 version_id)
const mergedFormValues = computed(() => ({
  ...(contextFilters.value || {}),
  ...(filterValues.value || {})
}))

const enableAutoDelete = computed(() => {
  return props.enableAutoCrud && props.enableDetail
})

const hasRowActions = computed(() => {
  // 追加行操作与内置动作合并后才决定是否显示操作列（extraRowActions 可为子表唯一动作源）
  return (rowActions.value?.length || 0) > 0
    || (props.extraRowActions?.length || 0) > 0
})

const PRIMARY_ACTION_SEMANTICS = ['create', 'new', 'add', 'insert', 'assign']

const primaryToolbarActions = computed(() => {
  const result = toolbarActions.value.filter(action =>
    PRIMARY_ACTION_SEMANTICS.some(s => action.key?.toLowerCase().includes(s))
  )
  console.debug('[MetaListPage] primaryToolbarActions:', {
    allActions: toolbarActions.value,
    filtered: result
  })
  return result
})

const secondaryToolbarActions = computed(() =>
  toolbarActions.value.filter(action =>
    !PRIMARY_ACTION_SEMANTICS.some(s => action.key?.toLowerCase().includes(s))
  )
)

const showDetailDrawer = ref(false)
// [FIX 2026-06-29] 保存当前详情行用于 title 显示 (objectType + objectName 格式)
const currentDetailRow = ref(null)
const selectedDetailId = ref(null)
const detailEditMode = ref(false)
const detailCreateMode = ref(false)
const tableKey = ref(0)

// 新建抽屉的初始值：把列表固定的父外键过滤条件（如 * _id）带入表单，
// 让「组内换算」这类关联分区的新增无需重复选择所属父对象。
const createInitialValues = computed(() => {
  const out = {}
  if (!props.initialFilters) return out
  for (const [key, val] of Object.entries(props.initialFilters)) {
    if (key.endsWith('_id') && val !== undefined && val !== null && val !== '') {
      out[key] = val
    }
  }
  return out
})

async function forceRefresh() {
  await refresh()
  tableKey.value++
}

const detailTitle = computed(() => {
  if (detailCreateMode.value) {
    return `新建 ${metaConfig.value?.name || ''}`
  }
  // [FIX 2026-06-29] 标题优先用 metaConfig.detail.title 或 metaConfig.name,
  //                  并自动追加 row.name (来自 rowActions 触发的当前行)
  //   1) 优先 metaConfig.detail.title (后端配置)
  //   2) 否则 metaConfig.name (前端元数据)
  //   3) 否则用 objectTypeService.getDetailLabel 自动产出 "关系详情"
  //   4) 追加 row.name (如果有)
  const base = metaConfig.value?.detail?.title
    || metaConfig.value?.name
    || objectTypeService.getDetailLabel(props.objectType, '')
  // 尝试从当前 currentDetailRow 获取对象名
  const targetRow = currentDetailRow.value
  const targetName = targetRow?.name || targetRow?.code || targetRow?.title || ''
  if (targetName && base) {
    return `${base} ${targetName}`
  }
  return base || '详情'
})

const showDeleteConfirm = ref(false)
const deleteConfirmTitle = ref('')
const deleteConfirmMessage = ref('')
const deleteLoading = ref(false)
const deleteTargetRow = ref(null)

const computedActionWidth = computed(() => {
  if (props.rowActionsWidth && props.rowActionsWidth !== 200) return props.rowActionsWidth
  const count = rowActions.value?.length || 0
  if (count === 0) return 80
  // 每个按钮约 70px (icon + text + padding + gap)
  return Math.max(100, count * 70 + 20)
})

function getColumnWidth(column) {
  // [M3] 用户拖拽后的实际宽度优先；不能再叠加排序/筛选图标补偿，否则每次拖拽都会变宽
  const saved = listPreferences.prefs.value.width[column.prop]
  if (Number.isFinite(saved) && saved > 0) return saved
  const base = column.width || column.minWidth || 120
  let extra = 0
  if (column.sortable) extra += 22
  if (column.filterable) extra += 18
  return base + extra
}

/* [M3 2026-11-16] 列设置：显示/隐藏、上下移序、恢复默认 */
function onHeaderDragEnd(newWidth, _oldWidth, column) {
  if (!isPreferencesEnabled.value) return
  const prop = column?.property || column?.prop
  if (!prop || !Number.isFinite(newWidth) || newWidth <= 0) return
  listPreferences.setWidth(prop, Math.round(newWidth))
}

function isColumnHidden(prop) {
  return hiddenColumnSet.value.has(prop)
}

function toggleColumnHidden(prop, visible) {
  const next = new Set(listPreferences.prefs.value.hidden)
  if (visible) {
    next.delete(prop)
  } else {
    // 至少保留一列，否则表格没有任何数据列
    if (preferredColumns.value.length <= 1) return
    next.add(prop)
  }
  listPreferences.setHidden([...next])
}

function moveColumn(index, delta) {
  const order = orderedColumns.value.map(c => c.prop)
  const target = index + delta
  if (target < 0 || target >= order.length) return
  const [moved] = order.splice(index, 1)
  order.splice(target, 0, moved)
  listPreferences.setColumnOrder(order)
}

function resetColumnPreferences() {
  listPreferences.patch({ columnOrder: [], hidden: [], width: {} })
}

/* [13.10 B3 2026-12-13] 命名视图：快照 = 列设置 + 分页 + 筛选 + 排序，整存整取。
 * 存储走 useListViewPresets（meta-ui:list-views:<objectType>），
 * 应用时仍走 listPreferences.patch 这唯一偏好通道，不另建列设置写入口。 */
const viewPresets = useListViewPresets({ objectType: props.objectType })
const {
  viewPresetNames,
  saveViewPreset,
  applyViewPreset,
  deleteViewPreset
} = useViewPresetActions({
  presets: viewPresets,
  isEnabled: isPreferencesEnabled,
  preferences: listPreferences,
  pagination,
  paginationConfig,
  filterValues,
  headerFilterValues,
  sortInfo,
  loadList,
  autoLoad: () => props.options.autoLoad !== false
})

/* [N3c-2 2026-12-14 / D14-09 2026-12-15] 角色视图切换：重载元数据 → 刷新列表 → URL 写回 `?variant=`。
 * - 仅由工具栏「角色视图」下拉触发，未声明 variant_access 的对象没有该入口；
 * - 同名切换不重载（setViewName 返回 false），避免无意义请求；
 * - `?view=` 留给呈现模式（table/board/calendar），角色视图不再覆盖它；
 * - 旧链接遗留的 `?view=<角色变体名>` 在切换时顺手清理；
 * - URL 写回是增强项：无 router（单测/嵌入式）或 replace 失败时静默跳过，不影响数据。 */
async function applyRoleView(name) {
  const next = name || null
  const changed = next === viewName.value ? false : await setViewName(next)
  if (changed) await loadList()
  try {
    const query = { ...(router?.currentRoute?.value?.query || {}) }
    if (next) query.variant = next
    else delete query.variant
    const legacyView = typeof query.view === 'string' ? query.view : ''
    if (legacyView && !LIST_VIEW_MODES.includes(legacyView)) delete query.view
    router?.replace?.({ query })
  } catch (e) {
    // 忽略：URL 仅是深链入口，失败不影响已切换的视图
  }
  return changed
}

const isExternallyControlled = computed(() => props.externalEditing !== null)

const isPageMode = computed(() => props.displayMode === 'page')

const isEmbeddedOrDialogMode = computed(() =>
  props.displayMode === 'dialog' || props.displayMode === 'embedded'
)

// page 模式：height="100%" 填满容器（依赖外层 flex 布局给出确定高度）
// dialog/embedded 模式：返回 null，使用 max-height
const tableHeight = computed(() => {
  if (isEmbeddedOrDialogMode.value) {
    return null
  }
  return '100%'
})
const tableMaxHeight = computed(() => {
  if (isEmbeddedOrDialogMode.value) {
    return 420
  }
  return null
})

const isCompactMode = computed(() => props.displayMode !== 'page')

const interactions = useMetaListInteractions(props, {
    emit,
    router,
    objectTypeRouteMap,
    sortInfo,
    tableRef,
    sortClickCycle,
    pagination,
    loadList,
    filterFields,
    filterValues,
    handleFilter,
    keyword,
    resetFilters,
    inlineEditMode,
    isExternallyControlled,
    enableDetailPage,
    enableAutoDelete,
    metaConfig,
    rowActions,
    forceRefresh,
    selectedDetailId,
    currentDetailRow,
    showDetailDrawer,
    detailCreateMode,
    detailEditMode,
    showDeleteConfirm,
    deleteConfirmTitle,
    deleteConfirmMessage,
    deleteLoading,
    deleteTargetRow,
    addNewRow,
    removeNewRow,
    message,
    handleBatchAction,
    handleBatchExport,
    handleBatchImport,
    getRowActions,
    selectedIds,
    selectedRows
  })

  const columnsState = useMetaListColumns(props, {
    emit,
    preferredColumns,
    extraColumns: computed(() => props.extraColumns),
    searchFields,
    paginationConfig,
    pagination,
    selectedIds,
    data,
    handleSelectionChange,
    getCellValue,
    columns,
    metaConfig,
    metaService,
    hasDetailPageRoute: interactions.hasDetailPageRoute
  })

  // 页面级 computed / 生命周期仍需直接引用子组合式返回的部分绑定
  const { isBusinessKeyColumn, cardPrimaryColumn, loadColumnEnums } = columnsState
  const { onRowAction } = interactions

watch(() => props.externalEditing, (val) => {
  if (val === null) return
  if (val === true) {
    if (inlineEditConfig.value?.enabled && !inlineEditMode.value) {
      inlineEditMode.value = true
    }
  } else {
    if (inlineEditMode.value) {
      cancelInlineEdit()
      inlineEditMode.value = false
    }
  }
})

// [NFR-007] 同时 watch data 和 columns，确保 objectType 变化后两者都更新再 doLayout
// [FIX v20 2026-08-26] 使用 row[config.rowKey] 而非 row.id，保证与 rowKey 配置一致
//   - 修复: SearchHelpDialog 用 :row-key="'value'" 但 selectedIds 中存的是 row.value
//     原代码用 row.id === row.value（巧合相等）能跑；但 rowKey 改为 'value' 后应保持一致
watch([data, columns], () => {
  nextTick(() => {
    // [FIX 2026-10-13] 卡片模式下 el-table 不渲染，tableRef 为 null。
    // 原代码只对 doLayout 做了 null 判断，下面的 toggleRowSelection
    // 是裸调用 —— 一旦卡片模式下有选中行且 data/columns 变化就会抛
    // TypeError。此处统一 early return：卡片的选择态由 isCardSelected
    // 直接读 selectedIds 渲染，不需要回写 el-table。
    if (!tableRef.value) return
    tableRef.value.doLayout()
    if (selectedIds.value.size === 0) return
    const rowKey = props.rowKey || 'id'
    data.value.forEach(row => {
      const rowKeyValue = row[rowKey]
      const isSelected = rowKeyValue != null && selectedIds.value.has(rowKeyValue)
      tableRef.value.toggleRowSelection(row, isSelected)
    })
  })
}, { flush: 'post' })

// [FR-008] 列枚举加载：columns 变化（含首次加载）后按 enum_type 拉取统一枚举
watch(() => columns.value.map(c => `${c.prop}:${c.enum_type || ''}`).join('|'), () => {
  loadColumnEnums()
})

watch(selectedIds, (newIds) => {
  nextTick(() => {
    if (!tableRef.value) return
    if (newIds.size === 0) {
      tableRef.value.clearSelection()
    }
  })
}, { flush: 'post' })

watch(data, (newData) => {
  if (newData) {
    emit('data-loaded', newData)
  }
}, { immediate: true })

watch(() => selectionConfig.value.enabled, (newVal, oldVal) => {
  if (newVal && !oldVal) {
    tableKey.value++
  }
})

let unsubscribeAction = null

onMounted(() => {
  unsubscribeAction = useListActionStore().registerHandler(props.objectType, handleMetaListAction)
  loadColumnEnums()
  loadPermissions()

  if (coordinator) {
    coordinator.register(`list:${props.objectType}`, forceRefresh)
  }

  const navParams = parseNavigationParams()
  if (navParams) {
    const filterParam = getNavigationFilterParam()
    if (Object.keys(filterParam).length > 0) {
      setContextFilters(filterParam)
    }
  }

  if (Object.keys(props.initialFilters).length > 0) {
    setContextFilters(props.initialFilters)
    if (props.options.autoLoad !== false) {
      refresh()
    }
  }
})

// [FIX 2026-06-30] 监听 initialFilters 变化, 重新应用过滤并刷新数据
//   之前只在 onMounted 应用一次, scope tree 勾选后 Tab 不刷新 → 显示全部
watch(() => props.initialFilters, (newFilters) => {
  if (!newFilters || Object.keys(newFilters).length === 0) return
  setContextFilters(newFilters)
  if (props.options.autoLoad !== false) {
    refresh()
  }
}, { deep: true })

// [FR-004] 路由级 keep-alive 恢复时刷新数据
// [FR-005] SAP Fiori iAppState 模式：路由切回时保留状态，不自动刷新
// 数据变更由 refreshCoordinator 处理，用户可手动点刷新按钮
onActivated(() => {
  if (props.objectType) {
    console.log(`[MetaListPage] onActivated: objectType=${props.objectType}, state preserved (no auto-refresh)`)
  }
})

onUnmounted(() => {
  if (unsubscribeAction) {
    unsubscribeAction()
    unsubscribeAction = null
  }
  if (coordinator) {
    coordinator.unregister(`list:${props.objectType}`)
  }
})

// [NFR-005] objectType 变化时重新注册事件处理器
watch(() => props.objectType, (newType, oldType) => {
  if (newType === oldType) return

  // 注销旧 objectType 的处理器
  if (unsubscribeAction) {
    unsubscribeAction()
  }
  if (coordinator) {
    coordinator.unregister(`list:${oldType}`)
  }

  // 注册新 objectType 的处理器
  unsubscribeAction = useListActionStore().registerHandler(newType, handleMetaListAction)
  if (coordinator) {
    coordinator.register(`list:${newType}`, forceRefresh)
  }

  // 重新加载权限
  loadPermissions()
})

// [FIX BUG-V015b 2026-06-26] 兜底：监听 window 事件总线
// 原 BUG: GenericObjectList 没 provide refreshCoordinator,
//        ObjectDetailPage.handleSaved 拿不到 coordinator → 无法通知 list 刷新.
// 修复: 即便没 coordinator, 也监听 'excel-diagram:list-refresh' 事件,
//       收到事件后 forceRefresh. 这是 GenericObjectList 路径的唯一可用机制.
const _windowEventHandler = (evt) => {
  const targetType = evt.detail?.objectType
  if (!targetType || targetType === props.objectType) {
    console.debug('[MetaListPage] excel-diagram:list-refresh → forceRefresh', evt.detail)
    forceRefresh()
  }
}
onMounted(() => {
  window.addEventListener('excel-diagram:list-refresh', _windowEventHandler)
})
onUnmounted(() => {
  window.removeEventListener('excel-diagram:list-refresh', _windowEventHandler)
})

watch(() => props.columnsOverride, (newVal, oldVal) => {
  if (newVal && Array.isArray(newVal) && newVal.length > 0 && !oldVal) {
    init(newVal)
  }
})

function handleMetaListAction(action, row) {
  onRowAction({ action, row })
}

return {
    ...metaList,
    router,
    message,
    objectTypeRouteMap,
    loadPermissions,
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
    PRIMARY_ACTION_SEMANTICS,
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
    viewPresetNames,
    saveViewPreset,
    applyViewPreset,
    deleteViewPreset,
    // [N3c-2 2026-12-14] 角色视图（viewName / roleViews 随 ...metaList 透出）
    applyRoleView,
    isExternallyControlled,
    isPageMode,
    isEmbeddedOrDialogMode,
    tableHeight,
    tableMaxHeight,
    isCompactMode,
    getIconComponent,
    getActionIcon,
    ...interactions,
    ...columnsState
  }
}
