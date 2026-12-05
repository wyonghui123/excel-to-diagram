<template>
  <MetaListPage
    :ref="setMetaListRef"
    :object-type="targetType"
    :display-mode="'embedded'"
    :columns-override="manyToManyColumns"
    :options="manyToManyOptions"
    :row-actions-override="manyToManyRowActions"
    :toolbar-actions-override="manyToManyToolbarActions"
    :batch-actions-override="manyToManyBatchActions"
    :enable-detail="false"
    :enable-auto-crud="false"
    :row-key="'id'"
    @action="handleEmbeddedAction($event)"
    @toolbar-action="handleToolbarAction($event)"
    @batch-action="handleBatchAction($event)"
  />
</template>

<script setup>
/**
 * [拆分 2026-12-05] AssociationSection 的多对多关联分支（many_to_many / reverse_many_to_many）。
 * 纯搬移自父组件，行为不变：查询 / 批量移除 / 选择器 / 表格全部在此子域。
 */
import { ref, computed, shallowRef, inject } from 'vue'
import { ElMessageBox } from 'element-plus'
import MetaListPage from '../MetaListPage/MetaListPage.vue'
import boService from '@/services/meta/boService'
import { useCrudMessage } from '@/composables/useCrudMessage'

const props = defineProps({
  section: {
    type: Object,
    required: true
  },
  objectType: {
    type: String,
    default: null
  },
  objectId: {
    type: [String, Number],
    default: null
  },
  targetType: {
    type: String,
    default: ''
  },
  uiConfig: {
    type: Object,
    default: () => ({})
  }
})

const emit = defineEmits(['open-assign', 'refresh', 'embedded-action'])

const message = useCrudMessage()

const hasRealObjectId = computed(() => {
  const id = props.objectId
  if (id == null || id === '' || id === 'new') return false
  const numId = Number(id)
  return !isNaN(numId) && numId > 0
})

function getAssociationConfig(assocName) {
  if (props.uiConfig?.associations) {
    const assocConfig = props.uiConfig.associations.find(a => a.name === assocName)
    if (assocConfig) {
      return assocConfig
    }
  }
  if (props.section.assocName === assocName || props.section.association === assocName) {
    return { target_type: props.section.association, ...props.section }
  }
  return {}
}

const registerMetaListRef = inject('registerMetaListRef', null)
const metaListRef = shallowRef(null)

function setMetaListRef(el) {
  if (el && metaListRef.value !== el) {
    metaListRef.value = el
    registerMetaListRef?.(props.section.key, el)
  }
}

const manyToManyColumns = computed(() => {
  const assocConfig = props.uiConfig?.associations?.find(a => a.name === props.section.assocName)
  return assocConfig?.display?.columns || null
})

const manyToManyFetcher = computed(() => {
  return (params) => {
    // [GUARD 2026-06-14] objectId='new' 是创建态, 后端 /bo/<type>/<id>/associations/<name> 期望 int id
    // 不拦截会触发 GET /api/v2/bo/role/new/associations/assigned_groups -> 404
    if (!hasRealObjectId.value) {
      return Promise.resolve({ success: true, data: { items: [], total: 0, counts: {} } })
    }
    return boService.queryAssociations(props.objectType, props.objectId, props.section.assocName, params)
  }
})

const manyToManyOptions = computed(() => ({
  autoLoad: true,
  pageSize: props.section.pageSize || 10,
  fetcher: manyToManyFetcher.value
}))

const manyToManyRowActions = computed(() => {
  // 如果有批量删除操作，则不显示单行删除按钮
  if (props.section.readonly) return []
  if (manyToManyBatchActions.value.length > 0) return []

  const assocConfig = props.uiConfig?.associations?.find(a => a.name === props.section.assocName)
  const unassignAction = assocConfig?.actions?.unassign
  return [{
    key: 'remove',
    label: unassignAction?.label || '移除',
    type: 'danger',
    variant: 'danger'
  }]
})

const manyToManyToolbarActions = computed(() => {
  const section = props.section
  const actions = section?.actions || []

  console.debug('[AssociationSection] manyToManyToolbarActions:', {
    assocName: section?.assocName,
    assocType: section?.assocType,
    readonly: section?.readonly,
    actions
  })

  if (section?.readonly) {
    console.debug('[AssociationSection] Skipping toolbar actions: readonly=true')
    return []
  }

  const hasAssignAction = actions.some(a => {
    if (typeof a === 'string') return a === 'assign'
    return a.key === 'assign' || a.id === 'assign'
  })

  if (!hasAssignAction) {
    console.debug('[AssociationSection] Skipping toolbar actions: no assign action')
    return []
  }

  const assocConfig = props.uiConfig?.associations?.find(a => a.name === section?.assocName)
  const result = [{
    key: 'assign',
    label: assocConfig?.actions?.assign?.label || '+ 添加',
    variant: 'primary'
  }]

  console.debug('[AssociationSection] Returning toolbar actions:', result)
  return result
})

const manyToManyBatchActions = computed(() => {
  const section = props.section
  if (section?.readonly) return []

  const actions = section?.actions || []
  const hasUnassignAction = actions.some(a => {
    if (typeof a === 'string') return a === 'unassign'
    return a.key === 'unassign' || a.id === 'unassign'
  })

  if (!hasUnassignAction) return []

  const assocConfig = props.uiConfig?.associations?.find(a => a.name === section?.assocName)
  return [{
    key: 'batch_unassign',
    label: assocConfig?.actions?.unassign?.label || '批量移除',
    variant: 'danger',
    confirm: assocConfig?.actions?.unassign?.confirm_message || '确定要移除选中的项目吗？'
  }]
})

function handleToolbarAction(action) {
  console.debug('[AssociationSection] handleToolbarAction:', { action, section: props.section })
  if (action.key === 'assign') {
    console.debug('[AssociationSection] Emitting open-assign with section:', props.section)
    emit('open-assign', props.section)
  }
}

async function handleBatchAction(event) {
  const { action, selectedIds, selectedRows } = event
  console.debug('[AssociationSection] handleBatchAction:', { action, selectedIds, selectedRows, section: props.section })

  if (action.key === 'batch_unassign') {
    const confirmMsg = action.confirm || '确定要移除选中的项目吗？'
    try {
      await ElMessageBox.confirm(confirmMsg, '批量移除', {
        confirmButtonText: '确定',
        cancelButtonText: '取消',
        type: 'warning'
      })
    } catch {
      return
    }

    const results = []
    const errors = []

    // [FIX 2026-06-08] 用后端 /batch_unassign 替代 N 次单条 unassign 循环
    // 原因：循环里第一条成功后,后端可能因 stale association_record_id 返回 404;
    //      且 N 次 HTTP 请求慢、不原子。后端 bo_api.py:585 已提供 batch_unassign 端点。
    // 重要：表格 row.id 是 **target_id (role.id)**，不是 through-table 行 id (group_roles.id)。
    //      之前 v1 unassign 循环误把 role.id 当 association_record_id 传给后端,所以后端查 group_roles 找不到。
    //      后端 /batch_unassign 接受 { target_ids, target_type } 直接按 role.id 删除,无需 SQL 反查。
    const assocConfig = getAssociationConfig(props.section.assocName)
    const batchTargetType = assocConfig?.target_type
    const targetIds = selectedRows.map(r => r.id).filter(id => id != null)
    if (targetIds.length === 0) {
      message.warning('没有可移除的记录')
      return
    }

    try {
      const result = await boService.batchUnassignAssociationsV2(
        props.objectType,
        props.objectId,
        props.section.assocName,
        {
          target_ids: targetIds,
          target_type: batchTargetType
        }
      )
      if (result && (result.success || result === true)) {
        results.push(...targetIds)
      } else {
        // 后端 batch_unassign 的 data.results 数组里每项含 success/target_id;
        // 失败项的 target_id 即本次请求里的 target_id 之一
        const resultsArr = result?.data?.results
        const failedIds = (Array.isArray(resultsArr) ? resultsArr : [])
          .filter(r => !r.success)
          .map(r => r.target_id)
        const failedSet = new Set(failedIds)
        const successIds = targetIds.filter(id => !failedSet.has(id))
        results.push(...successIds)
        targetIds.filter(id => failedSet.has(id)).forEach(id => {
          errors.push({ id, message: result?.message || '移除失败' })
        })
      }
    } catch (e) {
      targetIds.forEach(id => errors.push({ id, message: e.message }))
    }

    if (errors.length === 0) {
      message.success(`已移除 ${results.length} 项`)
    } else if (results.length > 0) {
      message.warning(`成功移除 ${results.length} 项，失败 ${errors.length} 项`)
    } else {
      message.error('移除失败')
    }

    boService._clearCache(props.objectType)
    await refresh()
    // [FIX 2026-06-08] 批量删除成功后清空 el-table 勾选状态。
    // 原因: refresh() 重新拉数据,但 el-table 内部的 selectionChange 状态没动,
    //      totalSelectedCount 仍然 > 0 → 工具栏 "已选择 N 项 / 清除选择 / 批量删除"
    //      持续显示,即便底层数据已删。clearAllSelection 由 MetaListPage
    //      defineExpose 暴露(L1480),走 tableRef.clearSelection() 把勾选清掉。
    if (results.length > 0 && metaListRef.value?.clearAllSelection) {
      metaListRef.value.clearAllSelection()
    }
    emit('refresh')
  }
}

async function handleEmbeddedAction({ action, row }) {
  emit('embedded-action', { action, row }, props.section)
  if (action?.key === 'remove' && row?.id) {
    try {
      const result = await boService.unassignAssociationV2(
        props.objectType,
        props.objectId,
        props.section.assocName,
        { association_record_id: row.id }
      )
      if (result && (result.success || result === true)) {
        message.success('已移除')
        boService._clearCache(props.objectType)
      } else {
        message.error('移除失败', result)
      }
    } catch (e) {
      console.error('[AssociationSection] unassign failed:', e)
      message.error('移除失败', e)
    }
    await refresh()
    emit('refresh')
  }
}

function refresh() {
  metaListRef.value?.refresh?.()
}

defineExpose({ refresh })
</script>