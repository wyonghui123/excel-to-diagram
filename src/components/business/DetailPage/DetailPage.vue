<template>
  <el-drawer
    v-if="!standalone"
    :model-value="visible"
    :title="drawerTitle"
    direction="rtl"
    size="50%"
    destroy-on-close
    @close="handleClose"
  >
    <DetailPageContent
      ref="contentRef"
      :standalone="false"
      :loading="loading"
      :error="error"
      :data="data"
      :meta-loaded="metaLoaded"
      :detail-description="detailDescription"
      :drawer-title="drawerTitle"
      :data-subtitle="dataSubtitle"
      :data-status="dataStatus"
      :data-status-type="dataStatusType"
      :hide-header="hideHeader"
      :sections="computedSections"
      :field-definitions="computedFieldDefs"
      :cascade="cascade"
      :actions="computedActions"
      :editing="internalEditing"
      :saving="saving"
      :object-type="objectType"
      :object-id="id"
      :rule-trace-config="ruleTraceConfig"
      :doc-flow-matched="docFlowMatched"
      :doc-flow-write-enabled="docFlowWriteEnabled"
      :doc-flow-write-disabled-reason="docFlowWriteDisabledReason"
      :doc-flow-allowed-rule-ids="docFlowAllowedRuleIds"
      :view-readonly="isViewReadonly"
      @refresh="handleRefresh"
      @update:editing="internalEditing = $event"
      @tab-change="handleTabChange"
      @field-update="handleFieldUpdate"
      @field-display-update="handleFieldDisplayUpdate"
      @out-mapping="handleOutMapping"
      @action="handleObjectPageAction"
      @row-action="handleRowAction"
    >
      <template v-for="(_, name) in $slots" :key="name" v-slot:[name]="slotProps">
        <slot :name="name" v-bind="slotProps || {}" />
      </template>
    </DetailPageContent>
  </el-drawer>

  <DetailPageContent
    v-else
    ref="contentRef"
    standalone
    :loading="loading"
    :error="error"
    :data="data"
    :meta-loaded="metaLoaded"
    :detail-description="detailDescription"
    :drawer-title="drawerTitle"
    :data-subtitle="dataSubtitle"
    :data-status="dataStatus"
    :data-status-type="dataStatusType"
    :hide-header="hideHeader"
    :sections="computedSections"
    :field-definitions="computedFieldDefs"
    :cascade="cascade"
    :actions="computedActions"
    :editing="internalEditing"
    :saving="saving"
    :object-type="objectType"
    :object-id="id"
    :rule-trace-config="ruleTraceConfig"
    :doc-flow-matched="docFlowMatched"
    :doc-flow-write-enabled="docFlowWriteEnabled"
    :doc-flow-write-disabled-reason="docFlowWriteDisabledReason"
    :doc-flow-allowed-rule-ids="docFlowAllowedRuleIds"
    :view-readonly="isViewReadonly"
    @refresh="handleRefresh"
    @update:editing="internalEditing = $event"
    @tab-change="handleTabChange"
    @field-update="handleFieldUpdate"
    @field-display-update="handleFieldDisplayUpdate"
    @out-mapping="handleOutMapping"
    @action="handleObjectPageAction"
    @row-action="handleRowAction"
  >
    <template v-for="(_, name) in $slots" :key="name" v-slot:[name]="slotProps">
      <slot :name="name" v-bind="slotProps || {}" />
    </template>
  </DetailPageContent>

  <!-- [2026-11-12] detail.actions 入参弹窗：input_fields 声明由 YAML 提供，
       形状对齐 StateTransitionButtons（field/label/type/required/options/default） -->
  <AppModal
    v-model="businessActionDialog.visible"
    :title="businessActionDialog.action?.label || '填写操作参数'"
    width="460"
    :close-on-click-overlay="false"
    @close="closeBusinessActionInputs(null)"
  >
    <div v-if="businessActionDialog.action?.confirmMessage" class="dp-action-confirm">
      {{ businessActionDialog.action.confirmMessage }}
    </div>
    <el-form label-position="top" @submit.prevent>
      <el-form-item
        v-for="field in businessActionDialog.fields"
        :key="field.field"
        :label="field.label || field.field"
        :required="!!field.required"
      >
        <el-select
          v-if="Array.isArray(field.options) && field.options.length"
          v-model="businessActionDialog.values[field.field]"
          :placeholder="field.placeholder || '请选择'"
          style="width: 100%"
        >
          <el-option
            v-for="opt in field.options"
            :key="opt.value !== undefined ? opt.value : opt"
            :label="opt.label !== undefined ? opt.label : opt"
            :value="opt.value !== undefined ? opt.value : opt"
          />
        </el-select>
        <el-date-picker
          v-else-if="field.type === 'date'"
          v-model="businessActionDialog.values[field.field]"
          type="date"
          value-format="YYYY-MM-DD"
          :placeholder="field.placeholder || '请选择日期'"
          style="width: 100%"
        />
        <el-input-number
          v-else-if="field.type === 'number'"
          v-model="businessActionDialog.values[field.field]"
          :controls="false"
          :placeholder="field.placeholder || ''"
          style="width: 100%"
        />
        <el-input
          v-else
          v-model="businessActionDialog.values[field.field]"
          :type="field.type === 'textarea' ? 'textarea' : 'text'"
          :rows="field.rows || 3"
          :placeholder="field.placeholder || ''"
        />
      </el-form-item>
      <p v-if="businessActionDialog.error" class="dp-action-error">{{ businessActionDialog.error }}</p>
    </el-form>
    <template #footer>
      <AppButton variant="secondary" @click="closeBusinessActionInputs(null)">取消</AppButton>
      <AppButton variant="primary" @click="confirmBusinessActionInputs">确定</AppButton>
    </template>
  </AppModal>

  <!-- [v70 2026-08-28] 权限体检弹窗：体检是权限集 object 的 validation action，
       入口在 ObjectPage/标题栏标准 action 区（objectType==='permission_set' 时显示） -->
  <PermissionAuditDialog
    v-if="showAuditDialog"
    :permission-set-id="id"
    @close="showAuditDialog = false"
  />

  <!-- [P1 UI 2026-10-25] 订单行展开：子表自定义行操作触发选配弹窗 -->
  <SalesOrderExpandDialog
    v-if="expandDialogState"
    :visible="expandDialogState.visible"
    :order-id="data?.id"
    :line="expandDialogState.row"
    @success="handleExpandSuccess"
    @update:visible="(val) => { if (!val) expandDialogState = null }"
  />

  <!-- 销售退货：详情页「生成退货订单」选行弹窗（复用来源生单的选行 + 数量交互） -->
  <ReturnOrderDialog
    v-model:visible="returnDialogVisible"
    :order-id="data?.id"
    @success="handleRefresh"
  />
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted, onActivated, inject, provide } from 'vue'
import { AppButton } from '@/components/ui/AppButton'
import { AppModal } from '@/components/ui/AppModal'
import { useBoAction } from '@/composables/useBoAction'
import { evaluateCondition } from '@/utils/safeExpression'
import PermissionAuditDialog from '@/components/business/security/PermissionAuditDialog.vue'
import SalesOrderExpandDialog from '@/components/business/SalesOrderExpandDialog.vue'
import ReturnOrderDialog from '@/components/business/SalesReturn/ReturnOrderDialog.vue'
import { useAuthStore } from '@/stores/authStore'
import { useDetailPage } from './useDetailPage'
import DetailPageContent from './DetailPageContent.vue'

// [FIX 2026-06-18] 关键修复：把 `const props = defineProps(...)` 移到 setup 顶部
//   原因：line 160-164 的 coordinatorRefreshKey computed 内部访问 props.id/objectType，
//   line 198 的 `watch(coordinatorRefreshKey, ...)` 创建时会立即执行 source 一次
//   （Vue 3 watch 默认行为：cb + flush !== 'post' 时会 effect.run() 拿 initialValue）。
//   访问 coordinatorRefreshKey.value → 触发 computed getter → 访问 props.id →
//   props 处于 TDZ（因为 const props = defineProps(...) 在 line 202）→
//   报 "ReferenceError: Cannot access 'props' before initialization"。
//
//   修复：把 `const props = defineProps(...)` 提前到 coordinator 之前。
//   注：defineProps 是 compiler macro，实际编译产物中会被 hoist 到 setup 顶部，
//   但为了与 watch 创建顺序对齐（避免任何 hoisting 失败），显式提前最稳。
const props = defineProps({
  modelValue: { type: Boolean, default: false },
  objectType: { type: String, required: true },
  id: { type: [String, Number], required: true },
  mode: { type: String, default: 'view' },
  createMode: { type: Boolean, default: false },
  editMode: { type: Boolean, default: false },
  statusField: { type: String, default: null },
  statusMap: { type: Object, default: () => ({}) },
  readonly: { type: Boolean, default: false },
  showDelete: { type: Boolean, default: true },
  showHistory: { type: Boolean, default: true },
  standalone: { type: Boolean, default: false },
  hideHeader: { type: Boolean, default: false },
  // 新建模式下的初始值（如从父对象关联分区进入时预填父外键）
  initialData: { type: Object, default: () => ({}) }
})

const emit = defineEmits(['update:modelValue', 'close', 'refresh', 'delete', 'loaded', 'saved', 'created'])

// 内容体子组件实例 → ObjectPage 实例（refreshAllSections / visibleActions /
// hasChildUnsavedChanges 等既有方法继续可用）。
const contentRef = ref(null)
const objectPageRef = computed(() => contentRef.value?.objectPageRef || null)

const {
  visible,
  loading,
  error,
  data,
  effectiveMode,
  internalEditing,
  saving,
  entityMeta,
  cascade,
  metaLoaded,
  fieldErrors,
  authStore,
  message,
  selectedVersionId,
  selectedVersion,
  ruleTraceConfig,
  docFlowMatched,
  docFlowWriteEnabled,
  docFlowWriteDisabledReason,
  docFlowAllowedRuleIds,
  drawerTitle,
  dataSubtitle,
  dataStatus,
  dataStatusType,
  computedFieldDefs,
  detailDescription,
  canEditRecord,
  isViewReadonly,
  computedSections,
  handleFieldUpdate,
  handleOutMapping,
  handleFieldDisplayUpdate,
  fetchObjectData,
  handleRefresh: handleRefreshInternal,
  loadEntityMeta,
  handleClose,
  handleTabChange,
  handleRowAction,
  handleExpandSuccess,
  handleSave,
  handleDelete,
  businessActionDialog,
  openBusinessActionInputs,
  closeBusinessActionInputs,
  confirmBusinessActionInputs,
  expandDialogState,
  returnDialogVisible,
  showAuditDialog
} = useDetailPage(props, { emit, objectPageRef, authStore: useAuthStore() })

// [FR-005] 字段级错误：后端 errors[] 按 field_id 归集后，经 provide 下发给
//   ObjectPageField（避免 ObjectPage → Content → FieldGroupSection 逐层透传）。
provide('fieldErrors', fieldErrors)

// [K10a 2026-11-20] 动作列装配：YAML 声明式动作 + 后端 available_actions 可用性过滤。
//   保留在父组件作为详情页对外契约的一部分（k10_platform_ui 静态契约依赖源文件）。
const computedActions = computed(() => {
  // [OM-UI-P0 2026-12-19] 历史时点只读态：隐藏全部写动作（详情头仅有编辑/保存/删除/业务动作）
  if (props.readonly || isViewReadonly.value) return []

  const isAddMode = effectiveMode.value === 'add' || props.id === 'new'

  if (isAddMode) {
    return [buildAction('save'), buildAction('cancel')]
  }

  const isSystemEnumType = props.objectType === 'enum_type' && data.value?.category === 'system'
  if (isSystemEnumType) {
    return []
  }

  const detailConfig = entityMeta.value?.ui_view_config?.detail
  const yamlActions = detailConfig?.actions || []
  // [K10a 2026-11-20] 后端按权限/条件/领域状态判定的动作可用性（缺省=全部可用）
  const availability = data.value?.available_actions || {}
  // [spec §13] YAML 动作分两类：业务动作（含 action 字段，派发 BO Action）
  //   与声明式动作（edit/delete 等，沿用 buildAction 语义）。
  //   业务动作按 permission 门控；声明式动作保持「非空即替换默认按钮」旧语义。
  const businessActions = yamlActions
    .filter(a => a && typeof a === 'object' && a.action)
    .filter(a => !a.permission || authStore.hasPermission(a.permission))
    // [S8 Wave C T43] visible_when：按当前单据数据决定业务动作是否出现
    //   （如订单未完全开票才显示「生成开票计划」、退货交货单不显示「生成销售发票」）
    .filter(a => !a.visible_when || evaluateCondition(a.visible_when, data.value, 'record'))
    // [K10a] 后端判定不可用（状态机/未验证/无权限）⇒ 不展示
    .filter(a => {
      const entry = availability[a.action]
      return !entry || entry.enabled !== false
    })
    .map(a => {
      const entry = availability[a.action] || {}
      return {
        id: a.id || a.action,
        key: a.id || a.action,
        label: a.label,
        icon: a.icon,
        variant: a.variant || a.type,
        container: a.container,
        action: a.action,
        params: a.params,
        // [2026-11-12] 确认文案与入参声明来自 detail.actions（后端 UIDetailViewConfig.actions）
        confirmMessage: a.confirm_message || a.confirmMessage,
        // [K10a] 领域 provider 可下发动态入参（含动态 options），优先于 YAML
        inputFields: Array.isArray(entry.input_fields)
          ? entry.input_fields
          : (a.input_fields || a.inputFields || []),
        // 需要自定义多行交互的动作（如退货选行）声明 dialog，由页面内弹窗承接
        dialog: a.dialog
      }
    })
  const declarativeActions = yamlActions.filter(
    a => typeof a === 'string' || !(a && typeof a === 'object' && a.action)
  )

  if (declarativeActions.length > 0) {
    const actions = declarativeActions.map(a => {
      if (typeof a === 'string') {
        return buildAction(a)
      }
      return {
        id: a.id || a.key,
        key: a.key || a.id,
        label: a.label,
        icon: a.icon,
        variant: a.variant || a.type,
        container: a.container
      }
    })
    actions.push(...businessActions)
    appendRoleAuditAction(actions)
    return actions
  }

  // [2026-11-12] 编辑入口按权限 + 单据状态门控（见 canEditRecord）
  const actions = canEditRecord.value ? [buildAction('edit')] : []
  if (internalEditing.value) {
    actions.push(buildAction('save'))
    actions.push(buildAction('cancel'))
  } else {
    actions.push(...businessActions)
    if (props.showDelete) {
      actions.push(buildAction('delete'))
    }
  }
  appendRoleAuditAction(actions)
  return actions
})

// [v70 2026-08-28] 权限集 object 的 validation action：权限体检。
//   仅浏览态显示（编辑中数据未落库，体检结果会误导）；新建模式无 permissionSetId 不显示。
//   [P4-新4 2026-08-29] Spec 16: 同时支持 'role' (历史) 和 'permission_set' (新) objectType
function appendRoleAuditAction(actions) {
  const isPermissionSet = props.objectType === 'permission_set' || props.objectType === 'role'
  if (isPermissionSet && !internalEditing.value && props.id !== 'new') {
    actions.push(buildAction('audit'))
  }
}

function buildAction(key) {
  const map = {
    edit: { id: 'edit', key: 'edit', label: '编辑', icon: 'edit', variant: 'primary' },
    save: { id: 'save', key: 'save', label: '保存', icon: 'save', variant: 'primary' },
    cancel: { id: 'cancel', key: 'cancel', label: '取消', icon: 'close', variant: 'secondary' },
    delete: { id: 'delete', key: 'delete', label: '删除', icon: 'delete', variant: 'danger' },
    // [v71 2026-08-28] 权限体检用 primary 变体：与标题栏 编辑/删除 视觉一致
    //   （该标题栏 danger 也渲染为品牌色填充，secondary 灰白会显得突兀）
    audit: { id: 'audit', key: 'audit', label: '权限体检', icon: 'search', variant: 'primary' }
  }
  return map[key] || { id: key, key, label: key, icon: key, variant: '' }
}

// [spec §13] 业务 Action 派发：YAML detail.actions 中声明 action 的按钮
//   → POST /api/v2/action/{actionId}，参数默认带 source_doc_id=当前对象 id。
async function runBusinessAction(action) {
  if (isViewReadonly.value) {
    message.warning('当前为历史时点只读视图，不可执行写操作')
    return
  }
  // 多行交互动作（如退货选行）由专用弹窗承接，不走标量入参弹窗
  if (action.dialog === 'sales_return_order') {
    returnDialogVisible.value = true
    return
  }
  let values = { ...(action.params || {}) }
  const fields = action.inputFields || []
  if (fields.length > 0) {
    const collected = await openBusinessActionInputs(action)
    if (!collected) return
    values = { ...values, ...collected }
  } else {
    const { ElMessageBox } = await import('element-plus')
    try {
      await ElMessageBox.confirm(
        action.confirmMessage || '确定要执行此操作吗？',
        action.label || '确认操作',
        { type: 'info', confirmButtonText: '确定', cancelButtonText: '取消' }
      )
    } catch {
      return
    }
  }

  const { call } = useBoAction()
  const result = await call(action.action, {
    source_doc_id: props.id,
    // [K10a] 部分领域 Action（如 Case）按 id/case_id 取记录；统一附带 id 兜底
    id: props.id,
    ...values
  })

  if (result?.success) {
    // [B2 §5.3 ①] 业务动作可返回软告警（如招聘需求提交时编制超预算）：
    //   动作成功但附带 capacity_warning 时用 warning 提示，不当作失败。
    const warning = result.data?.capacity_warning
    if (warning) {
      message.warning(warning, 6000)
    }
    message.success(result.message || '操作成功')
    handleRefresh()
  } else {
    message.error(result?.message || '操作失败')
  }
}

async function handleObjectPageAction({ action }) {
  // [OM-UI-P3 2026-12-19] 业务动作（YAML detail.actions 带 action 字段）优先派发，
  // 避免 id 为 submit / cancel 等通用词时被误判为表单保存/取消编辑动作。
  if (action.action) {
    await runBusinessAction(action)
    return
  }
  const key = action.key || action.id

  switch (key) {
    case 'edit':
      internalEditing.value = true
      break

    case 'cancel':
      if (objectPageRef.value?.hasChildUnsavedChanges?.()) {
        try {
          const { ElMessageBox } = await import('element-plus')
          await ElMessageBox.confirm(
            '关联数据有未保存的修改，确定要放弃吗？',
            '提示',
            { type: 'warning', confirmButtonText: '放弃', cancelButtonText: '取消' }
          )
        } catch {
          return
        }
        objectPageRef.value?.cancelAllChildMetaLists?.()
      }
      internalEditing.value = false
      if (effectiveMode.value === 'add') {
        emit('close')
      }
      break

    case 'save':
      await handleSave()
      break

    case 'delete':
      await handleDelete()
      break

    case 'audit':
      // [v70 2026-08-28] 角色 validation action：打开权限体检弹窗
      showAuditDialog.value = true
      break

    case 'print':
      // [B6] 打印当前详情页（浏览器打印）
      window.print()
      break

    default:
      // [spec §13] 业务 Action：YAML 声明 action 的按钮
      if (action.action) {
        await runBusinessAction(action)
      }
  }
}

// [L1 2026-06-18] 注入 refreshCoordinator，详情页与列表页共享刷新信号
//   设计动机：metalist 稳定化（FR-005/FR-007）使用 refreshCoordinator 事件总线实现
//   "保留状态 + 显式刷新"模式。详情页缺这套机制，导致：
//     1) 列表页保存/删除后，详情页没有 trigger 接收
//     2) 详情页的 association 子列表切 tab 后 stale
//   L1 接入 coordinator；L2 让 ObjectPageContent 暴露 refreshAllSections()；
//   L3 加 onActivated 保留状态（对齐 metalist FR-005）。
const coordinator = inject('refreshCoordinator', null)

// 门面：保持既有函数签名，内部委托到 useDetailPage（L1-L3 静态约束依赖这两个入口）。
async function fetchData(options = {}) {
  return fetchObjectData(options)
}

async function handleRefresh(payload = {}) {
  return handleRefreshInternal(payload)
}

// [L1] refreshKey：详情页用 objectType + id 区分实例。
//   区别于 metalist 的 `list:${objectType}`（单 objectType 单实例），
//   详情页可能同时打开同 objectType 的不同对象（如多 tab 浏览器），必须带 id。
const coordinatorRefreshKey = computed(() =>
  coordinator && props.id && props.id !== 'new' && !props.createMode
    ? `detail:${props.objectType}:${props.id}`
    : null
)

// [L1] 协调器回调：刷新当前详情对象（主数据 + 所有 association 子列表）
async function coordinatorRefresh() {
  try {
    await handleRefresh({})
  } catch (e) {
    console.warn('[DetailPage] coordinatorRefresh handleRefresh error:', e)
  }
  if (objectPageRef.value?.refreshAllSections) {
    try {
      await objectPageRef.value.refreshAllSections()
    } catch (e) {
      console.warn('[DetailPage] coordinatorRefresh refreshAllSections error:', e)
    }
  }
}

// [L1] 协调器注册/注销：监听 objectType/id 变化时 re-register
//   不在 standalone 创建模式注册（无效 id）；不在 main_content tab 隐藏时注册
//   （onActivated 处理）。仅在详情页真正有数据时挂回调。
let _registeredCoordinatorKey = null
function syncCoordinatorRegistration() {
  if (!coordinator) return
  if (_registeredCoordinatorKey && _registeredCoordinatorKey !== coordinatorRefreshKey.value) {
    coordinator.unregister(_registeredCoordinatorKey)
    _registeredCoordinatorKey = null
  }
  if (coordinatorRefreshKey.value && !_registeredCoordinatorKey) {
    coordinator.register(coordinatorRefreshKey.value, coordinatorRefresh)
    _registeredCoordinatorKey = coordinatorRefreshKey.value
    console.debug(`[DetailPage] coordinator registered: ${_registeredCoordinatorKey}`)
  }
}
watch(coordinatorRefreshKey, syncCoordinatorRegistration)

onMounted(() => {
  if (effectiveMode.value === 'add') {
    // [FIX 2026-06-18] add 模式保护：onMounted 只在真正首次 mount 时清空 data。
    //   如果 ObjectDetailPage 被 keep-alive 缓存（detailPageEverMounted=true），
    //   DetailPage 不 unmount，onMounted 不重复触发。
    //   但防御性判断：data 已存在就不动它。
    if (data.value === null) {
      data.value = {}
    }
    if (selectedVersionId.value) {
      data.value.version_id = selectedVersionId.value
      data.value.version_id_display = selectedVersion.value?.name || ''
    }
    loading.value = false
  } else {
    fetchData()
  }
  loadEntityMeta()
  // [L1 2026-06-18] 首次挂载时确保 coordinator 已注册
  //   放在 onMounted 而非 setup top-level，是因为 coordinator 必须在 component setup
  //   完成后才存在（provide 通常在父组件 setup 末尾）。watch(coordinatorRefreshKey)
  //   会捕获后续变化。
  syncCoordinatorRegistration()
})

onUnmounted(() => {
  // [L1 2026-06-18] 组件销毁时注销 coordinator 回调，避免内存泄漏
  if (coordinator && _registeredCoordinatorKey) {
    coordinator.unregister(_registeredCoordinatorKey)
    _registeredCoordinatorKey = null
  }
})

// [L3 2026-06-18] 对齐 metalist FR-005：路由切回保留状态，不自动刷新
//   设计动机：ObjectDetail 在 App.vue 的 cachedRouteNames 中（keep-alive），
//   切走再回来时如果自动 fetchData 会导致：
//     1) 闪烁（loading → data）
//     2) 丢失未提交的编辑
//     3) 丢失用户的滚动位置 / 选中项 / 折叠状态
//   刷新由 coordinator 显式触发（boService 写后），或用户手动点刷新按钮。
//   仅 console.debug 留痕，便于排查"为什么切回来不刷"。
// [FIX 2026-06-19] bfcache 兜底 fetch: 关闭浏览器重开时浏览器用 bfcache 恢复整页，
//   DetailPage 不重新 mount, onMounted 不触发, data.value 仍是 null,
//   会显示空白. 修复: 在 onActivated 兜底, 仅当 data 为 null 且是 view 模式时 fetch.
//   守护: data 不为 null (in-app 切走切回) → 不重复 fetch, 保留滚动位置.
// [FIX 2026-06-20] bfcache force-refresh: 上面 onActivated 兜底 fetch 命中 baseService 5 分钟 cache,
//   返回 stale data (可能没有 display_values), UI 显示 "-". 修复: 用 forceRefresh=true
//   绕过 cache, 强制后端 fresh fetch. 频率低 (仅 bfcache 恢复触发), 性能可接受.
onActivated(() => {
  if (coordinatorRefreshKey.value) {
    console.debug(`[DetailPage] onActivated: ${coordinatorRefreshKey.value}, state preserved (no auto-refresh, internalEditing=${internalEditing.value})`)
  }
  // [FIX 2026-06-19] bfcache 兜底 fetch
  // [FIX 2026-06-20] + forceRefresh 绕过 5min cache
  if (data.value === null && props.id && props.mode !== 'add' && props.id !== 'new') {
    const traceId = (typeof crypto !== 'undefined' && crypto.randomUUID)
      ? crypto.randomUUID().replace(/-/g, '')
      : `t-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
    console.debug(`[DetailPage] onActivated force-refresh fetch, id: ${props.id}, trace_id=${traceId}`)
    fetchData({ forceRefresh: true })
  }
})

defineExpose({
  get visibleActions() { return objectPageRef.value?.visibleActions },
  internalEditing,
  handleObjectPageAction,
  handleRefresh
})
</script>

<style scoped lang="scss">
/* [2026-11-12] detail.actions 入参弹窗：说明文案 / 校验错误提示 */
.dp-action-confirm {
  margin-bottom: var(--spacing-sm);
  padding: var(--spacing-sm) var(--spacing-md);
  border-radius: var(--radius-sm, 6px);
  background: var(--color-bg-secondary, var(--color-fill-2, #f4f6f8));
  color: var(--color-text-secondary);
  font-size: 13px;
  line-height: 1.6;
}

.dp-action-error {
  margin: 0;
  color: var(--color-danger, #d93026);
  font-size: 12px;
}
</style>