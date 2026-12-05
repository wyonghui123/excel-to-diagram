import { computed, nextTick, ref } from 'vue'
import { resolveDetailBasePath, resolveDetailPath } from '@/router/detailPathResolver'
import { canPerformAction as _canPerformActionByPolicy } from '@/services/meta/actionPolicyService'
import { boService } from '@/services/meta/boService'

/**
 * [T14 拆分] MetaListPage 交互动作：排序、筛选、工具栏/批量/行操作、路由跳转、
 * 详情抽屉开关与删除确认。纯搬移自 MetaListPage.vue 的 <script setup>，不改变行为。
 */
export function useMetaListInteractions (props, ctx) {
  const {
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
  } = ctx

function handleRowClick(row, column, event) {
  emit('row-click', { row, column, event })
}

function handleRowDblClick(row, column, event) {
  emit('row-dblclick', { row, column, event })
}

// ========== [FIX 2026-06-10] 自定义列头排序指示器 ==========
// 当用户使用自定义 #header slot 时, Element Plus 内置 sort 图标不会渲染.
// 这里手动添加三态排序指示器 (无 → 升序 → 降序 → 无).
// 点击列名或排序图标都触发 onSortIndicatorClick.

/**
 * 获取当前列的排序状态类
 * - 'is-asc'  升序激活
 * - 'is-desc' 降序激活
 * - ''        无排序 (默认)
 */
function getSortIndicatorClass(column) {
  if (!column?.sortable) return ''
  const prop = column.prop
  if (!prop || !sortInfo.value) return ''
  if (sortInfo.value.prop !== prop) return ''
  if (sortInfo.value.order === 'ascending') return 'is-asc'
  if (sortInfo.value.order === 'descending') return 'is-desc'
  return ''
}

/**
 * 获取排序指示器的 tooltip
 */
function getSortIndicatorTitle(column) {
  if (!column?.sortable) return ''
  const cls = getSortIndicatorClass(column)
  if (cls === 'is-asc') return '当前升序，点击切换为降序'
  if (cls === 'is-desc') return '当前降序，点击取消排序'
  return '点击按此列排序'
}

/**
 * 三态切换排序: 无 → 升序 → 降序 → 无
 * [FIX 2026-06-11] 使用独立 clickCycle Map 维护状态, 不依赖 Element Plus 内部状态
 */
function onSortIndicatorClick(column) {
  if (!column?.sortable || !tableRef.value) return
  const prop = column.prop
  if (!prop) return

  // 1. 检测是否切换到新列: 如果是, 重置该列的 cycle 为 0
  const prevProp = sortClickCycle.value.get('__lastProp')
  if (prevProp !== prop) {
    // 重置所有列的 cycle
    sortClickCycle.value.clear()
    sortClickCycle.value.set('__lastProp', prop)
  }

  // 2. 获取当前列的 cycle (0=无, 1=升序, 2=降序)
  const currentCycle = sortClickCycle.value.get(prop) || 0

  // 3. 计算下一个状态
  let nextCycle, nextOrder
  if (currentCycle === 0) {
    // 无排序 → 升序
    nextCycle = 1
    nextOrder = 'ascending'
  } else if (currentCycle === 1) {
    // 升序 → 降序
    nextCycle = 2
    nextOrder = 'descending'
  } else {
    // 降序 → 取消排序
    nextCycle = 0
    nextOrder = null
  }

  // 4. 更新 cycle 状态
  sortClickCycle.value.set(prop, nextCycle)

  // 5. 立即同步本地 sortInfo, 避免 handleSortChange 时序问题
  sortInfo.value = {
    prop: nextOrder ? prop : null,
    order: nextOrder
  }

  // 6. 同步 Element Plus 内部状态 (用于表头高亮)
  // order 参数: 'ascending' / 'descending' / null
  if (nextOrder) {
    tableRef.value.sort(prop, nextOrder)
  } else {
    tableRef.value.clearSort()
  }

  // 7. 触发数据加载
  // 重要: 直接调用 loadList 而不是等 sort-change 事件, 避免重复请求
  pagination.current = 1
  loadList()
}

/**
 * 点击列名 (非图标) 也触发排序
 */
function onHeaderTitleClick(column) {
  if (!column?.sortable) return
  onSortIndicatorClick(column)
}

/**
 * 处理 FK 链接的 drawer 模式导航
 * 在当前 MetaListPage 的 drawer 中打开目标对象类型的详情
 */
function handleFkNavigate({ objectType, id, displayValue }) {
  // 如果目标对象类型跟当前列表相同，直接用当前 drawer
  if (objectType === props.objectType) {
    selectedDetailId.value = id
    detailEditMode.value = false
    detailCreateMode.value = false
    showDetailDrawer.value = true
    return
  }

  // 不同对象类型：导航到独立页面（跨对象类型 drawer 需要额外支持）
  router.push({ path: resolveDetailPath(objectType, id) }).catch(() => {})
}

const advancedFilterVisible = ref(false)

const hiddenFilterFields = computed(() => {
  return filterFields.value.filter(field => field.defaultVisible === false)
})

function handleFilterChange(key, value) {
  filterValues.value[key] = value
}

function resetAdvancedFilters() {
  hiddenFilterFields.value.forEach(field => {
    filterValues.value[field.key] = undefined
  })
  handleFilter(filterValues.value)
}

function onKeywordSearch() {
  pagination.current = 1
  loadList()
}

function onResetFilters() {
  // 使用 composable 的 resetFilters，它会保留 contextFilters
  keyword.value = ''
  resetFilters()
}

/**
 * 判断是否可以执行 CRUD 操作
 */
function canPerformCrud() {
  if (!props.rowMutability) return true
  return props.rowMutability !== 'locked'
}

function canDelete(row) {
  // [P1-B 2026-07-25] 委托给 actionPolicyService, 统一行级状态规则
  //   规则源: services/actionPolicyService.js#canPerformAction
  //   - locked: 禁
  //   - extensible + is_system: 禁
  //   - 其他: 允许
  const policy = _canPerformActionByPolicy(
    { key: 'delete' },
    row,
    { rowMutability: props.rowMutability }
  )
  return policy.allowed
}

/**
 * 获取过滤后的工具栏按钮
 * 基于 rowMutability 和编辑模式过滤
 */
function getFilteredToolbarActions(actions) {
  if (!canPerformCrud()) return []
  
  const filtered = actions.filter(action => {
    const key = action.key?.toLowerCase()
    // edit 按钮：只在非编辑模式下显示
    if (key === 'edit' || key === '编辑') {
      return !inlineEditMode.value
    }
    return true
  })
  return filtered
}

function onToolbarAction(action) {
  console.log('[MetaListPage] onToolbarAction 被调用, action.key:', action.key)
  
  // 先 emit toolbar-action 事件，让父组件有机会处理
  emit('toolbar-action', action)
  
  if (action.key === 'create' || action.key === '新建' || action.key === 'new') {
    if (isExternallyControlled.value && !inlineEditMode.value) {
      inlineEditMode.value = true
      emit('request-edit')
      nextTick(() => {
        addNewRow()
      })
      return
    }
    if (inlineEditMode.value) {
      addNewRow()
      return
    }
  }
  
  onRowAction({ action, row: null })
}

function onBatchAction(action) {
  console.log('[MetaListPage] onBatchAction 被调用, action.key:', action.key, 'selectedIds:', selectedIds.value)

  // 外部批量动作（如单据流派生）：emit 后由父组件负责弹窗，不进入内置处理
  if (action.key === 'doc_flow_derive') {
    emit('batch-action', {
      action,
      selectedIds: selectedIds.value,
      selectedRows: selectedRows.value
    })
    return
  }

  // emit batch-action 事件，让父组件处理
  // 对于 batch_unassign 等自定义批量操作，由父组件完全处理
  emit('batch-action', {
    action,
    selectedIds: selectedIds.value,
    selectedRows: selectedRows.value
  })
  
  // 对于已知的内置批量操作，调用 useMetaList 的 handleBatchAction
  // batch_unassign 由父组件处理，不再调用 handleBatchAction
  if (action.key !== 'batch_unassign') {
    handleBatchAction(action)
  }
}

function handleDropdownCommand(actionKey, row) {
  const actions = getRowActions(row)
  const action = actions.find(a => a.key === actionKey)
  if (action) {
    onRowAction({ action, row })
  }
}

function onRowAction(payload) {
  const { action, row } = payload
  console.log('[MetaListPage] onRowAction 被调用, action.key:', action.key, 'container:', action.container)

  if (action.container === 'page') {
    navigateToPage(action, row)
    emit('action', payload)
    return
  }

  if (action.key === 'create') {
    if (hasDetailPageRoute()) {
      navigateToDetailPageForCreate()
    } else if (enableDetailPage.value && !hasCustomDialog('create')) {
      openCreateDrawer()
    } else {
      emit('create', payload)
    }
  } else if (action.key === 'edit') {
    if (hasDetailPageRoute()) {
      navigateToDetailPage(row)
    } else if (enableDetailPage.value && !hasCustomDialog('edit')) {
      openDetailDrawer(row, true)
    } else {
      emit('edit', payload)
    }
  } else if (action.key === 'delete') {
    if (enableAutoDelete.value && !hasCustomDialog('delete')) {
      openDeleteConfirm(row, action)
    } else {
      emit('delete', payload)
    }
  } else if (action.key === 'detail' || action.key === 'view') {
    if (hasDetailPageRoute()) {
      navigateToDetailPage(row)
    } else if (enableDetailPage.value && !hasCustomDialog('detail')) {
      openDetailDrawer(row, false)
    } else {
      emit('detail', payload)
    }
  } else if (action.key === 'export') {
    handleBatchExport()
  } else if (action.key === 'import') {
    handleBatchImport()
  } else {
    // 其他自定义 action，默认 emit
    emit('action', payload)
  }
}

function hasDetailPageRoute() {
  return metaConfig.value?.list?.detail_mode === 'page'
}

function navigateToDetailPage(row) {
  const listConfig = metaConfig.value?.list
  const basePath = resolveDetailBasePath(props.objectType, { detailPath: listConfig?.detail_path })
  router.push({ path: `${basePath}/${row.id}` }).catch(() => {})
}

function navigateToDetailPageForCreate() {
  const listConfig = metaConfig.value?.list
  const basePath = resolveDetailBasePath(props.objectType, { detailPath: listConfig?.detail_path })
  router.push({ path: basePath, query: { mode: 'add' } }).catch(() => {})
}

function navigateToPage(action, row) {
  const listConfig = metaConfig.value?.list
  const target = action.target || props.objectType
  let routePath = ''
  const query = {}

  if (action.target) {
    const basePath = objectTypeRouteMap.value[target] || `/${target.replace(/_/g, '-')}`
    routePath = basePath
    query[`${props.objectType}_id`] = row.id
    query.id = row.id
    query.name = row.name || row.code || row.display_name
    query.mutability = row.mutability
  } else {
    const basePath = listConfig?.detail_path || `/${props.objectType.replace(/_/g, '-')}`
    routePath = `${basePath}/${row.id}`
  }

  if (action.params) {
    Object.entries(action.params).forEach(([key, value]) => {
      if (typeof value === 'string' && value.startsWith('{') && value.endsWith('}')) {
        const fieldKey = value.slice(1, -1)
        query[key] = row[fieldKey]
      } else {
        query[key] = value
      }
    })
  }

  console.log('[MetaListPage] navigateToPage path:', routePath, 'query:', JSON.stringify(query))

  router.push({
    path: routePath,
    query
  }).catch(err => {
    console.error('[MetaListPage] 路由跳转失败:', err)
  })
}

function hasCustomDialog(actionKey) {
  return false
}

function openCreateDrawer() {
  detailCreateMode.value = true
  detailEditMode.value = false
  selectedDetailId.value = null
  currentDetailRow.value = null  // [FIX 2026-06-29] 清空 current row
  showDetailDrawer.value = true
}

function openDetailDrawer(row, editMode = false) {
  detailCreateMode.value = false
  selectedDetailId.value = row.id
  currentDetailRow.value = row  // [FIX 2026-06-29] 保存当前行供 title 使用
  detailEditMode.value = editMode
  showDetailDrawer.value = true
}

function handleColumnLinkClick(row, column) {
  const link = column.link
  if (!link || !link.path) return

  const query = {}
  if (link.params) {
    Object.entries(link.params).forEach(([key, value]) => {
      if (typeof value === 'string' && value.startsWith('{{') && value.endsWith('}}')) {
        const fieldKey = value.slice(2, -2)
        query[key] = row[fieldKey] !== undefined ? row[fieldKey] : value
      } else {
        query[key] = value
      }
    })
  }

  router.push({ path: link.path, query }).catch(() => {})
}

function handleBusinessKeyClick(row) {
  const detailAction = rowActions.value.find(a => a.key === 'detail' || a.key === 'view')
  if (detailAction?.container === 'page' || hasDetailPageRoute()) {
    navigateToDetailPage(row)
  } else {
    openDetailDrawer(row, false)
  }
}

function handleDetailClose() {
  selectedDetailId.value = null
  detailEditMode.value = false
  detailCreateMode.value = false
}

function handleDetailCreated(createdData) {
  detailCreateMode.value = false
  emit('create', { row: createdData })
  if (createdData?.id) {
    showDetailDrawer.value = false
    selectedDetailId.value = null
    forceRefresh()
  } else {
    forceRefresh()
  }
}

function handleDetailSaved(savedData) {
  detailEditMode.value = false
  forceRefresh()
  emit('edit', { row: savedData })
}

function handleDetailDelete(deletedDetail) {
  forceRefresh()
  emit('delete', { row: deletedDetail })
}

function openDeleteConfirm(row, action) {
  deleteTargetRow.value = row
  deleteConfirmTitle.value = action.confirmTitle || '删除确认'

  const displayNameField = metaConfig.value?.display_name_field
  const displayValue = (displayNameField && row[displayNameField])
    || row.name || row.code || row.display_name || row.username || row.id

  deleteConfirmMessage.value = action.confirm || `确定要删除「${displayValue}」吗？`
  showDeleteConfirm.value = true
}

async function executeDelete() {
  if (!deleteTargetRow.value) return

  const targetId = deleteTargetRow.value.id
  // [FIX 2026-06-13] 未保存的新行 (_isNew=true / __new_xxx) 走本地移除,
  // 不能调 boService.delete, 否则会触发 404/500 (BEFORE FIX BUG)
  const isNewRow = deleteTargetRow.value._isNew === true ||
                   (typeof targetId === 'string' && targetId.startsWith('__new_'))

  deleteLoading.value = true
  try {
    if (isNewRow) {
      // 本地移除新行 (useMetaList 提供的 API)
      const removed = removeNewRow(targetId)
      if (removed) {
        message.deleted('数据')
      } else {
        // 兜底：理论上不会出现 (isNewRow 已先判断过)
        message.info('已取消该新增行')
      }
      showDeleteConfirm.value = false
      deleteTargetRow.value = null
      return
    }

    const result = await boService.delete(props.objectType, targetId)
    if (result.success) {
      message.deleted('数据')
      showDeleteConfirm.value = false
      deleteTargetRow.value = null
      await forceRefresh()
    } else {
      message.deleteFailed('数据')
    }
  } catch (e) {
    message.deleteFailed('数据')
  } finally {
    deleteLoading.value = false
  }
}

  return {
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
    executeDelete
  }
}
