<template>
  <div class="rts">
    <div v-if="sectionActions.length" class="rts-toolbar">
      <el-button
        v-for="act in sectionActions"
        :key="act.key"
        size="small"
        :type="act.variant === 'danger' ? 'danger' : 'primary'"
        plain
        @click="triggerAction(act, null)"
      >
        {{ act.label }}
      </el-button>
    </div>
    <div v-if="loading" class="rts-loading">
      <el-skeleton :rows="3" animated />
    </div>
    <el-alert
      v-else-if="error"
      :title="error"
      type="error"
      show-icon
      :closable="false"
    >
      <template #default>
        <el-button size="small" link type="primary" @click="load">重试</el-button>
      </template>
    </el-alert>
    <el-empty
      v-else-if="!rows.length"
      :description="emptyText"
      :image-size="60"
    />
    <el-table
      v-else
      :data="rows"
      :row-key="rowKey"
      size="small"
      border
      max-height="360"
    >
      <el-table-column
        v-for="col in tableColumns"
        :key="col.field"
        :prop="col.field"
        :label="col.label"
        :width="col.width"
        :min-width="col.minWidth"
        :align="col.align"
        show-overflow-tooltip
      >
        <template #default="{ row }">
          <slot :name="`cell-${col.field}`" :row="row" :value="row[col.field]">
            {{ formatValue(row[col.field]) }}
          </slot>
        </template>
      </el-table-column>
      <el-table-column v-if="rowActions.length" label="操作" width="200" fixed="right">
        <template #default="{ row }">
          <el-button
            v-for="act in visibleRowActions(row)"
            :key="act.key"
            size="small"
            link
            :type="act.variant === 'danger' ? 'danger' : 'primary'"
            @click="triggerAction(act, row)"
          >
            {{ act.label }}
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <AppModal
      v-model="actionDialog.visible"
      :title="actionDialog.action?.label || '填写操作参数'"
      width="460"
      :close-on-click-overlay="false"
      @close="closeActionDialog(null)"
    >
      <div v-if="actionDialog.action?.confirmMessage" class="rts-action-confirm">
        {{ actionDialog.action.confirmMessage }}
      </div>
      <el-form label-position="top" @submit.prevent>
        <el-form-item
          v-for="field in actionDialog.fields"
          :key="field.field"
          :label="field.label || field.field"
          :required="!!field.required"
        >
          <el-date-picker
            v-if="field.type === 'date'"
            v-model="actionDialog.values[field.field]"
            type="date"
            value-format="YYYY-MM-DD"
            :placeholder="field.placeholder || '请选择日期'"
            style="width: 100%"
          />
          <el-input-number
            v-else-if="field.type === 'number'"
            v-model="actionDialog.values[field.field]"
            :controls="false"
            :placeholder="field.placeholder || ''"
            style="width: 100%"
          />
          <el-input
            v-else
            v-model="actionDialog.values[field.field]"
            :type="field.type === 'textarea' ? 'textarea' : 'text'"
            :rows="field.rows || 3"
            :placeholder="field.placeholder || ''"
          />
        </el-form-item>
        <p v-if="actionDialog.error" class="rts-action-error">{{ actionDialog.error }}</p>
      </el-form>
      <template #footer>
        <el-button @click="closeActionDialog(null)">取消</el-button>
        <el-button type="primary" @click="confirmActionDialog">确定</el-button>
      </template>
    </AppModal>
  </div>
</template>

<script setup>
/**
 * RemoteTableSection — 通用只读远程表格分区（OM-UI-P0）。
 *
 * 元数据驱动：接口/参数/列全部来自 section.props（detailSections 解析 YAML remote_table），
 * 支持 params_from_context（as_of/include_history）与父行占位符；不做任何领域分支。
 * [OM-UI-P2 2026-12-19] 支持声明式行动作/区动作（复用 input_fields/confirm_message 弹窗）。
 */
import { ref, computed, watch, onMounted, inject } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { AppModal } from '@/components/ui/AppModal'
import { apiV1, apiV2, apiRoot } from '@/utils/httpClient'
import { useAuthStore } from '@/stores/authStore'
import { useBoAction } from '@/composables/useBoAction'
import { evaluateCondition } from '@/utils/safeExpression'
import {
  normalizeColumns,
  normalizeRemoteActions,
  resolveActionParams,
  buildRemoteTableRequest,
  extractRemoteRows,
  formatRemoteCell
} from './remoteTableUtils'
import { splitEndpoint } from '@/components/business/RemoteHierarchyTree/treeUtils'

const props = defineProps({
  section: { type: Object, required: true },
  objectType: { type: String, default: '' },
  objectId: { type: [String, Number], default: '' },
  parentData: { type: Object, default: () => ({}) }
})
const emit = defineEmits(['refresh'])

const viewContext = inject('hubViewContext', null)
const loading = ref(false)
const error = ref('')
const rows = ref([])

const sectionProps = computed(() => props.section?.props || {})
const emptyText = computed(() => sectionProps.value.emptyText || '暂无数据')
const rowKey = computed(() => sectionProps.value.rowKey || 'id')
const tableColumns = computed(() => normalizeColumns(sectionProps.value.columns))
const paramsFromContext = computed(() => sectionProps.value.paramsFromContext || null)
const allActions = computed(() => normalizeRemoteActions(
  sectionProps.value.actions || props.section?.actions || []
))
const isReadonly = computed(() => (
  viewContext?.readonly === true || sectionProps.value.readonly === true
))

function hasPermission(permission) {
  if (!permission) return true
  try {
    return useAuthStore().hasPermission(permission)
  } catch {
    return true
  }
}

function isActionVisible(action, rowData) {
  if (!hasPermission(action.permission)) return false
  if (!action.visibleWhen) return true
  return evaluateCondition(action.visibleWhen, rowData || props.parentData || {}, 'record')
}

const sectionActions = computed(() => {
  if (isReadonly.value) return []
  return allActions.value.filter(
    (act) => act.scope === 'section' && isActionVisible(act, props.parentData || {})
  )
})
const rowActions = computed(() => {
  if (isReadonly.value) return []
  return allActions.value.filter((act) => act.scope === 'row')
})

function visibleRowActions(row) {
  return rowActions.value.filter((act) => isActionVisible(act, row))
}

function formatValue(value) {
  return formatRemoteCell(value)
}

const actionDialog = ref({
  visible: false, action: null, fields: [], values: {}, error: '', resolve: null
})

function openActionDialog(action) {
  const fields = action.inputFields || []
  const values = {}
  fields.forEach((field) => {
    if (field.default !== undefined) values[field.field] = field.default
  })
  return new Promise((resolve) => {
    actionDialog.value = {
      visible: true, action, fields, values, error: '', resolve
    }
  })
}

function closeActionDialog(result) {
  const resolve = actionDialog.value.resolve
  actionDialog.value = {
    visible: false, action: null, fields: [], values: {}, error: '', resolve: null
  }
  resolve?.(result)
}

function confirmActionDialog() {
  const state = actionDialog.value
  const missing = (state.fields || []).find(
    (field) => field.required && !String(state.values[field.field] ?? '').trim()
  )
  if (missing) {
    state.error = `请填写${missing.label || missing.field}`
    return
  }
  closeActionDialog({ ...state.values })
}

async function triggerAction(action, row) {
  if (isReadonly.value) {
    ElMessage.warning('当前为历史时点只读视图，不可执行写操作')
    return
  }
  const payload = resolveActionParams(action.params, {
    row,
    objectId: props.objectId,
    parentData: props.parentData
  })
  if ((action.inputFields || []).length > 0) {
    const collected = await openActionDialog(action)
    if (!collected) return
    Object.assign(payload, collected)
  } else if (action.confirmMessage) {
    try {
      await ElMessageBox.confirm(action.confirmMessage, action.label || '确认操作', {
        type: 'info', confirmButtonText: '确定', cancelButtonText: '取消'
      })
    } catch {
      return
    }
  }
  const rowId = row && row.id !== undefined && row.id !== null ? row.id : props.objectId
  const { call } = useBoAction()
  const result = await call(action.action, {
    id: rowId,
    source_doc_id: rowId,
    ...payload
  })
  if (result?.success) {
    ElMessage.success(result.message || '操作成功')
    await load()
    emit('refresh', { refreshSections: true })
  } else {
    ElMessage.error(result?.message || '操作失败')
  }
}

async function load() {
  const endpointRaw = sectionProps.value.endpoint
  if (!endpointRaw) {
    rows.value = []
    error.value = '分区未声明 endpoint'
    return
  }
  loading.value = true
  error.value = ''
  try {
    const request = buildRemoteTableRequest({
      endpoint: endpointRaw,
      query: sectionProps.value.query,
      paramsFromContext: paramsFromContext.value,
      objectId: props.objectId,
      parentData: props.parentData,
      viewContext
    })
    const { version, path } = splitEndpoint(request.endpoint)
    const namespace = version === 'v2' ? apiV2 : (version === 'root' ? apiRoot : apiV1)
    const result = await namespace.get(path, { params: request.params })
    if (result && result.success === false) {
      error.value = result.message || '加载失败'
      rows.value = []
      return
    }
    rows.value = extractRemoteRows(result).rows
  } catch (e) {
    error.value = String(e?.message || e)
    rows.value = []
  } finally {
    loading.value = false
  }
}

watch(
  () => [
    props.objectId,
    sectionProps.value.endpoint,
    JSON.stringify(sectionProps.value.query || {}),
    viewContext?.contextKey
  ],
  () => { load() }
)

onMounted(load)

defineExpose({ refresh: load, reload: load })
</script>

<style scoped>
.rts {
  padding: 4px 0;
}
.rts-toolbar {
  display: flex;
  gap: 8px;
  margin-bottom: 8px;
}
.rts-loading {
  padding: 8px 0;
}
.rts-action-confirm {
  margin-bottom: 12px;
  color: var(--color-text-secondary, #666);
  line-height: 1.5;
}
.rts-action-error {
  margin: 0;
  color: var(--color-danger, #d93025);
  font-size: 13px;
}
</style>
