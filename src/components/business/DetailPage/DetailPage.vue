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
    <div class="detail-page">
      <div v-if="loading" class="dp-loading">
        <AppIcon name="refresh" size="24" class="spin" />
        <span>加载中...</span>
      </div>

      <div v-else-if="error" class="dp-error">
        <AppIcon name="warning" size="24" />
        <p>{{ error }}</p>
        <AppButton variant="primary" size="sm" @click="handleRefresh">重试</AppButton>
      </div>

      <div v-else-if="!data" class="dp-empty">
        <AppIcon name="warning" size="24" />
        <p>未找到数据</p>
      </div>

      <div v-else class="dp-content">
        <div v-if="detailDescription" class="dp-self-note">
          <AppIcon name="info" size="sm" />
          <span>{{ detailDescription }}</span>
        </div>
        <slot name="default" :data="data" />
        <ObjectPage
          v-if="!$slots.default && metaLoaded"
          ref="objectPageRef"
          :title="drawerTitle"
          :subtitle="dataSubtitle"
          :status="dataStatus"
          :status-type="dataStatusType"
          :show-back-button="false"
          :sections="computedSections"
          :form-data="data"
          :field-definitions="computedFieldDefs"
          :cascade-fields="cascade.cascadeFields?.value"
          :is-cascade-field="cascade.isCascadeField"
          :get-cascade-parent="cascade.getParentField"
          :actions="computedActions"
          :editing="internalEditing"
          :saving="saving"
          :auto-load-meta="true"
          :object-type="objectType"
          :object-id="id"
          :card-size="'sm'"
          :loading="false"
          size="sm"
          :hide-header="hideHeader"
          @tab-change="handleTabChange"
          @field-update="handleFieldUpdate"
          @field-display-update="handleFieldDisplayUpdate"
          @out-mapping="handleOutMapping"
          @update:editing="internalEditing = $event"
          @action="handleObjectPageAction"
          @row-action="handleRowAction"
        >
          <template v-for="section in computedSections" :key="section.key" #[`section-${section.key}`]>
            <RuleTracePanel
              v-if="section.key === 'rule_trace'"
              :object-type="objectType"
              :record-id="id"
              :scenarios="ruleTraceConfig.scenarios || []"
              :codes="ruleTraceConfig.codes || []"
            />
            <AmountBreakdownPanel
              v-else-if="section.key === 'amount_trace'"
              :object-type="objectType"
              :record-id="id"
              @recalculated="handleRefresh()"
            />
            <AttachmentSection
              v-else-if="section.key === 'attachments'"
              :object-type="objectType"
              :object-id="id"
              :section="section"
            />
            <slot v-else :name="`section-${section.key}`" :data="data" />
          </template>
        </ObjectPage>
        <div v-if="docFlowMatched" class="dp-doc-flow">
          <h4 class="dp-doc-flow__title">单据流追溯</h4>
          <DocFlowTracePanel :object-type="objectType" :record-id="id" />
        </div>
        <div v-if="!$slots.default && !metaLoaded" class="dp-loading-inline">
          <AppIcon name="refresh" size="16" class="spin" />
          <span>加载配置中...</span>
        </div>
      </div>
    </div>

  </el-drawer>

  <div v-else class="detail-page detail-page--standalone">
    <div v-if="loading" class="dp-loading">
      <AppIcon name="refresh" size="24" class="spin" />
      <span>加载中...</span>
    </div>

    <div v-else-if="error" class="dp-error">
      <AppIcon name="warning" size="24" />
      <p>{{ error }}</p>
      <AppButton variant="primary" size="sm" @click="handleRefresh">重试</AppButton>
    </div>

    <div v-else-if="!data" class="dp-empty">
      <AppIcon name="warning" size="24" />
      <p>未找到数据</p>
    </div>

    <div v-else class="dp-content">
      <!-- [2026-10-21 自解释说明] 「这是什么」说明横幅。
           只读面（party_internal / org_legal_entity）的对象名是技术口径，
           用户单看字段无法判断这是自家公司还是外部单位 → 详情页顶部给一句业务语言说明。
           文案由 YAML 的 ui_view_config.detail.description 提供，缺省不渲染。 -->
      <div v-if="detailDescription" class="dp-self-note">
        <AppIcon name="info" size="sm" />
        <span>{{ detailDescription }}</span>
      </div>
      <slot name="default" :data="data" />
      <ObjectPage
        v-if="!$slots.default && metaLoaded"
        ref="objectPageRef"
        :title="drawerTitle"
        :subtitle="dataSubtitle"
        :status="standalone ? '' : dataStatus"
        :status-type="dataStatusType"
        :show-back-button="false"
        :sections="computedSections"
        :form-data="data"
        :field-definitions="computedFieldDefs"
        :cascade-fields="cascade.cascadeFields?.value"
        :is-cascade-field="cascade.isCascadeField"
        :get-cascade-parent="cascade.getParentField"
        :actions="computedActions"
        :editing="internalEditing"
        :saving="saving"
        :auto-load-meta="true"
        :object-type="objectType"
        :object-id="id"
        :card-size="'sm'"
        :loading="false"
        size="sm"
        :hide-header="hideHeader"
        @tab-change="handleTabChange"
        @field-update="handleFieldUpdate"
        @field-display-update="handleFieldDisplayUpdate"
        @out-mapping="handleOutMapping"
        @update:editing="internalEditing = $event"
        @action="handleObjectPageAction"
        @row-action="handleRowAction"
      >
        <template v-for="section in computedSections" :key="section.key" #[`section-${section.key}`]="sectionData">
          <RuleTracePanel
            v-if="section.key === 'rule_trace'"
            :object-type="objectType"
            :record-id="id"
            :scenarios="ruleTraceConfig.scenarios || []"
            :codes="ruleTraceConfig.codes || []"
          />
          <AmountBreakdownPanel
            v-else-if="section.key === 'amount_trace'"
            :object-type="objectType"
            :record-id="id"
            @recalculated="handleRefresh()"
          />
          <AttachmentSection
            v-else-if="section.key === 'attachments'"
            :object-type="objectType"
            :object-id="id"
            :section="section"
          />
          <!-- Always render slot if provided by parent -->
          <slot v-else :name="`section-${section.key}`" :data="data" />
        </template>
      </ObjectPage>
      <div v-if="docFlowMatched" class="dp-doc-flow">
        <h4 class="dp-doc-flow__title">单据流追溯</h4>
        <DocFlowTracePanel :object-type="objectType" :record-id="id" />
      </div>
      <div v-if="!$slots.default && !metaLoaded" class="dp-loading-inline">
        <AppIcon name="refresh" size="16" class="spin" />
        <span>加载配置中...</span>
      </div>
    </div>
  </div>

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
import { ref, computed, watch, nextTick, onMounted, onUnmounted, onActivated, inject, provide } from 'vue'
import { useMessage } from '@/composables/useMessage'
import { useCrudMessage } from '@/composables/useCrudMessage'
import { useVersionContext } from '@/composables/useVersionContext'
import { useFormCascade } from '@/composables/useCascadeSelect'
import metaService from '@/services/metaService'
import boService from '@/services/boService'
import { objectTypeService } from '@/services/objectTypeService'
import { AppButton } from '@/components/ui/AppButton'
import { AppIcon } from '@/components/ui/AppIcon'
import { AppModal } from '@/components/ui/AppModal'
import { ObjectPage } from '@/components/business/ObjectPage'
import PermissionAuditDialog from '@/components/business/security/PermissionAuditDialog.vue'
import SalesOrderExpandDialog from '@/components/business/SalesOrderExpandDialog.vue'
import ReturnOrderDialog from '@/components/business/SalesReturn/ReturnOrderDialog.vue'
import RuleTracePanel from '@/components/business/RuleTrace/RuleTracePanel.vue'
import AmountBreakdownPanel from '@/components/business/AmountTrace/AmountBreakdownPanel.vue'
import AttachmentSection from '@/components/business/ObjectPage/AttachmentSection.vue'
import DocFlowTracePanel from '@/components/business/DocFlow/DocFlowTracePanel.vue'
import { listRules } from '@/services/docFlowService'
import { useAuthStore } from '@/stores/authStore'
import { useBoAction } from '@/composables/useBoAction'
import { evaluateCondition } from '@/utils/safeExpression'
import { normalizeValidationErrors } from '@/utils/validationErrors'
import { buildDetailSections } from './detailSections'
import { buildDetailFieldDefs } from './detailFieldDefs'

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

// [L1 2026-06-18] 注入 refreshCoordinator，详情页与列表页共享刷新信号
//   设计动机：metalist 稳定化（FR-005/FR-007）使用 refreshCoordinator 事件总线实现
//   "保留状态 + 显式刷新"模式。详情页缺这套机制，导致：
//     1) 列表页保存/删除后，详情页没有 trigger 接收
//     2) 详情页的 association 子列表切 tab 后 stale
//   L1 接入 coordinator；L2 让 ObjectPageContent 暴露 refreshAllSections()；
//   L3 加 onActivated 保留状态（对齐 metalist FR-005）。
const coordinator = inject('refreshCoordinator', null)

// [v1.7 2026-11-07] 规则推导分区元数据：BO YAML 的 ui_view_config.detail.rule_trace
const authStore = useAuthStore()
const ruleTraceConfig = computed(
  () => entityMeta.value?.ui_view_config?.detail?.rule_trace || {}
)

// [单据流 2026-11-08] 平台级追溯面板：规则命中当前 BO（源或目标）即渲染，
//   不要求 BO YAML 重复声明 detail.facets。
// [2026-11-12] 兼容行级规则：单据头（vendor_invoice）与行（vendor_invoice_line）
//   是两张表，规则只声明到行级；头级实例通过 `<bo>_line` 等后缀规则关联，
//   故按「等于或前缀命中」判定，否则头级详情页永不显示追溯面板。
const docFlowRules = ref([])
const docFlowMatched = computed(() => docFlowRules.value.some((rule) => {
  const t = props.objectType
  return rule.source_bo === t || rule.target_bo === t
    || String(rule.source_bo || '').startsWith(`${t}_`)
    || String(rule.target_bo || '').startsWith(`${t}_`)
}))

async function loadDocFlowRules() {
  try {
    const data = await listRules({})
    docFlowRules.value = data.rules || []
  } catch (error) {
    docFlowRules.value = []
  }
}

onMounted(loadDocFlowRules)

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

const { selectedVersionId, selectedVersion } = useVersionContext()

const emit = defineEmits(['update:modelValue', 'close', 'refresh', 'delete', 'loaded', 'saved', 'created'])

const message = useMessage()
const crudMessage = useCrudMessage()

// [FR-005] 字段级错误：后端 errors[] 按 field_id 归集后，经 provide 下发给
//   ObjectPageField（避免 ObjectPage → Content → FieldGroupSection 逐层透传）。
const fieldErrors = ref({})
provide('fieldErrors', fieldErrors)

function applyValidationErrors(result) {
  const { fieldErrors: mapped } = normalizeValidationErrors(result)
  fieldErrors.value = mapped
}

function clearValidationErrors() {
  if (Object.keys(fieldErrors.value).length > 0) fieldErrors.value = {}
}

/**
 * 根据 httpStatus/result.code 把后端错误归类成更友好、更具体的中文消息
 *
 * 设计动机：
 *   原 `message.error(result.message || '保存失败')` 在 403 无 body.message 时
 *   会显示 `请求失败: 403` 这种用户看不懂的字符串。这里按统一错误码分类，
 *   让前端行为与 `useCrudMessage` 的设计目标一致：
 *     - 显式 401/403/404/422 → 显示对应的权限/资源/校验提示
 *     - 其余 → 透传 result.message 或 fallback
 *
 * 参考：`useMetaList.handleError` 内 [FIX 2026-06-08] 403 静默策略。
 *   列表加载场景下 403 不弹 toast (由页面绘制权限空态)，但保存/编辑场景下
 *   用户已经"主动操作"，必须告知结果，否则会和当前工单一样陷入"无声失败"。
 *
 * @param {object} result - boService.update/create 返回的 { success, message, code, httpStatus }
 * @param {string} fallback - 默认文案
 * @returns {string}
 */
function resolveFailureMessage(result, fallback) {
  if (!result) return fallback
  const status = result.httpStatus
  const code = result.code

  if (status === 403 || code === 'FORBIDDEN' || code === 'ERR_403_FORBIDDEN') {
    return '您没有权限执行此操作，请联系管理员'
  }
  if (status === 401 || code === 'UNAUTHORIZED' || code === 'ERR_401_UNAUTHORIZED') {
    return '登录已过期，请重新登录后再试'
  }
  if (status === 404 || code === 'NOT_FOUND' || code === 'ERR_404_NOT_FOUND') {
    return '记录不存在或已被删除'
  }
  if (status === 422 || code === 'VALIDATION_ERROR' || code === 'ERR_422_VALIDATION') {
    return result.message || '提交的数据格式不正确'
  }
  // 其他情况：使用后端 message，没有则用兜底
  return result.message || fallback
}

const visible = computed({
  get: () => props.modelValue,
  set: (val) => emit('update:modelValue', val)
})
const loading = ref(false)
const error = ref(null)
const data = ref(null)

const effectiveMode = computed(() => {
  if (props.createMode) return 'add'
  if (props.editMode) return 'edit'
  return props.mode
})

const internalEditing = ref(effectiveMode.value === 'add' || effectiveMode.value === 'edit')

// [FR-005] 进入编辑态时清空上一轮字段错误，避免旧错误一直挂在输入框上。
watch(internalEditing, (val) => {
  if (val) clearValidationErrors()
})
const saving = ref(false)

const entityMeta = ref(null)
// [R25 2026-07-24] 反向推导期间跳过级联清空
//   syncDerivedHierarchyFields 更新 domain_id/sub_domain_id 时,
//   watchParentChanges 误清空下游 service_module_id
const isSyncingDerived = ref(false)
const cascade = useFormCascade(
  computed(() => entityMeta.value),
  computed(() => data.value || {})
)
const metaLoaded = ref(false)

// [FIX 2026-06-29] 用于 drawer 标题加对象名 (objectType + objectName 格式)
const objectName = ref('')
function updateObjectName(data) {
  if (!data) return
  const primary = entityMeta.value?.display_name_field
  const nameFields = primary ? [primary] : ['name', 'username', 'title', 'code', 'label']
  for (const f of nameFields) {
    if (data[f]) {
      objectName.value = String(data[f])
      return
    }
  }
  objectName.value = ''
}

async function loadEntityMeta() {
  if (!props.objectType) {
    console.warn('[DetailPage] [WARNING] loadEntityMeta: objectType 为空，跳过')
    metaLoaded.value = true
    return
  }
  if (metaLoaded.value) {
    return
  }
  try {
    const result = await metaService.getUIConfig(props.objectType)
    if (result.success) {
      entityMeta.value = result.data
      _applyFieldDefaults()
    } else {
      console.warn(`[DetailPage] [WARNING] getUIConfig 失败:`, result.message || '无消息')
    }
  } catch (e) {
    console.warn('[DetailPage] Failed to load entity meta:', e)
  } finally {
    metaLoaded.value = true
    // [FIX] 启动 FK 级联监听：父字段变化时清空下游 formData。
    // 工具函数 (useFormCascade.initialize -> clearAllDownstream) 已实现，
    // 但需要 entityMeta 加载完才有 cascade_select 配置可用。
    // 这里 fire-and-forget：watch 注册是同步的，inferParentFields 只在编辑模式有意义。
    if (entityMeta.value?.cascade_select?.length) {
      cascade.initialize(() => isSyncingDerived.value)
    }
  }
}

function _applyFieldDefaults() {
  const isAddMode = effectiveMode.value === 'add' || props.id === 'new'
  if (!isAddMode || !entityMeta.value?.fields) return
  if (!data.value) data.value = {}
  let changed = false
  // 先合并调用方传入的初始值（预填父外键等），再让字段 default 兜底，避免默认值覆盖显式初始值
  for (const [key, val] of Object.entries(props.initialData || {})) {
    if (val !== undefined && val !== null && val !== '' && data.value[key] === undefined) {
      data.value[key] = val
      changed = true
    }
  }
  for (const f of entityMeta.value.fields) {
    if (f.default !== undefined && f.default !== null && data.value[f.id] === undefined) {
      data.value[f.id] = f.default
      changed = true
    }
  }
  if (changed) {
    data.value = { ...data.value }
  }
}

const hasAuditAspect = computed(() => {
  if (!entityMeta.value) return false
  const aspects = entityMeta.value.aspects || []
  return aspects.includes('audit_aspect')
})

const drawerTitle = computed(() => {
  // [FIX 2026-06-29] 使用 getDetailLabel 自动产出 "objectLabel 详情 [objectName]" 格式
  //   - add 模式: "新建objectLabel"
  //   - view 模式 + 有 name: "objectLabel 详情 objectName"
  //   - view 模式 + 无 name: "objectLabel 详情"
  const metaLabel = entityMeta.value?.name || entityMeta.value?.label
  if (effectiveMode.value === 'add') {
    const objectLabel = metaLabel || objectTypeService.getLabel(props.objectType)
    return `新建${objectLabel}`
  }
  // [FIX 2026-10-11] view 模式优先用 ui-config 的对象中文名 (entityMeta.name):
  //   列表页抽屉场景 objectTypeService.labels 可能未就绪 → getLabel 走 _humanize
  //   英文 fallback, 标题显示 "Item Group详情"。entityMeta 来自 /meta/<type>/ui-config,
  //   不依赖初始化时序。
  if (metaLabel) {
    return objectName.value ? `${metaLabel}详情 ${objectName.value}` : `${metaLabel}详情`
  }
  return objectTypeService.getDetailLabel(props.objectType, objectName.value)
})

const dataSubtitle = computed(() => {
  return ''
})

const STATUS_FIELD_CANDIDATES = ['status', 'is_active', 'state', 'enabled', 'active']

function getStatusFieldName() {
  if (!entityMeta.value?.fields) return 'status'
  for (const candidate of STATUS_FIELD_CANDIDATES) {
    const found = entityMeta.value.fields.find(f =>
      (f.id || f.name) === candidate || f.semantics?.status === true
    )
    if (found) return found.id || found.name
  }
  return 'status'
}

// [FIX 2026-10-11] 徽标 value→label 映射:
//   数据源 = ui-config 的 entityMeta.fields[].enum_values (schema_loader 已透传),
//   兜底 fields[].options; 此前直接 String(val) → 徽标显示原始英文值 (active)
function findStatusOption(val) {
  const statusField = getStatusFieldName()
  const field = (entityMeta.value?.fields || []).find(f => (f.id || f.name) === statusField)
  const options = field?.enum_values || field?.options || []
  return options.find(o => o.value === val || String(o.value) === String(val)) || null
}

const dataStatus = computed(() => {
  if (!data.value) return ''
  const statusField = getStatusFieldName()
  const val = data.value[statusField]
  console.debug('[DetailPage] dataStatus computed:', { statusField, val, data: data.value })
  if (val === undefined || val === null) return ''
  if (typeof val === 'boolean') return val ? '启用中' : '已停用'
  const opt = findStatusOption(val)
  if (opt?.label) return String(opt.label)
  return String(val)
})

// [FIX 2026-10-11] enum color → ObjectPageHeader statusType 映射:
//   组件仅支持 default/primary/success/warning/error (见 ObjectPageHeader.vue validator),
//   el-tag 体系的 info(灰) 对应 default, danger 对应 error
const STATUS_COLOR_TO_TYPE = {
  success: 'success', warning: 'warning',
  danger: 'error', error: 'error',
  primary: 'primary', info: 'default', default: 'default'
}

const dataStatusType = computed(() => {
  if (!data.value) return 'default'
  const statusField = getStatusFieldName()
  const val = data.value[statusField]
  if (typeof val === 'boolean') return val ? 'success' : 'error'
  const opt = findStatusOption(val)
  if (opt?.color) return STATUS_COLOR_TO_TYPE[opt.color] || 'default'
  return 'default'
})

const computedFieldDefs = computed(() => buildDetailFieldDefs({
  entityMeta: entityMeta.value,
  effectiveMode: effectiveMode.value,
  id: props.id
}))

// [2026-10-21 自解释说明] 详情页顶部「这是什么」说明文案。
//   来源: YAML 的 ui_view_config.detail.description（业务语言，非技术口径）。
//   用途: 只读面的对象名（内部治理台账 / 法人主体）是技术命名，用户单看标题与字段
//         无法判断这是自家公司还是外部单位 → 用一句说明消除歧义。
const detailDescription = computed(() => {
  return entityMeta.value?.ui_view_config?.detail?.description || ''
})

// [2026-11-12] 编辑按钮门控（P0）：
//   1) 权限：权限码 v249 起为单段式 `{bo}:{action}`；管理员直通。
//   2) 状态：状态枚举含 draft 的单据类对象仅草稿可编辑（已提交/已过账走业务动作）；
//      主数据（无 draft 生命周期）维持可编辑。
//   此前无条件渲染 → 已过账单据仍显示编辑，点击后后端拒绝。
const canEditRecord = computed(() => {
  if (!authStore.user) return false
  const bo = props.objectType
  if (!(authStore.isAdmin
    || authStore.hasPermission(`${bo}:edit`)
    || authStore.hasPermission(`${bo}:update`))) {
    return false
  }
  const statusField = getStatusFieldName()
  const field = (entityMeta.value?.fields || []).find(
    (f) => (f.id || f.name) === statusField
  )
  const options = field?.enum_values || field?.options || []
  const hasDraftLifecycle = options.some(
    (o) => String(o?.value ?? o).toLowerCase() === 'draft'
  )
  if (!hasDraftLifecycle) return true
  return String(data.value?.[statusField] ?? '').toLowerCase() === 'draft'
})

const computedActions = computed(() => {
  if (props.readonly) return []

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

const computedSections = computed(() => buildDetailSections({
  entityMeta: entityMeta.value,
  effectiveMode: effectiveMode.value,
  id: props.id,
  internalEditing: internalEditing.value,
  data: data.value,
  hasAuditAspect: hasAuditAspect.value,
  isSystemField,
  authStore
}))

watch(() => props.modelValue, (val) => {
  if (val) {
    loadEntityMeta()
  } else {
    internalEditing.value = false
  }
})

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

// [FIX 2026-06-18] watch 触发时**不再粗暴重置 internalEditing**
//   原 BUG：当用户切到编辑态（internalEditing=true）→ app 顶部 tab 切走再切回，
//   route 变化触发 watch，effectiveMode 仍是 'view'，导致 internalEditing 被重置为 false，
//   详情页"刷新成浏览态"。
//
//   现在的策略（三态判断）：
//     1) 首次 mount (immediate)：由 setup 里的 `ref(effectiveMode.value === 'add' || 'edit')`
//        正确初始化 internalEditing；watch 只记录日志，不重置。
//     2) 旧 objectType 有效 → 新 objectType 变 undefined/null：用户在 app 顶部 tab 切走，
//        保留 internalEditing 等所有状态，等待切回。
//     3) 新 objectType 有效 + 与旧 objectType 不同：切换到不同对象，重置 internalEditing。
//     4) 同一对象 mode 变化：仅当 effectiveMode 变为 'add'/'edit' 时进入编辑态；
//        变 'view' 时保留 internalEditing（让用户主动取消）。
watch(() => [props.objectType, props.id, props.mode, props.createMode, props.editMode], (newVal, oldVal) => {
  // [FIX 2026-06-18] immediate 时 oldVal 是 undefined，不能解构成数组。
  //   旧代码 [oldObjectType, oldId, ...] = undefined 报
  //   "TypeError: undefined is not iterable (cannot read property Symbol(Symbol.iterator))"。
  //   改为先取 newVal，内部检查 oldVal。
  const [newObjectType, newId, newMode, newCreateMode, newEditMode] = newVal
  const isFirstRun = oldVal === undefined
  if (isFirstRun) {
    // 首次执行：setup 已正确初始化 internalEditing；onMounted 会处理数据加载
    // 这里什么都不做，避免覆盖 internalEditing 和重复 fetch
    console.debug('[DetailPage] watch (first run): internalEditing initialized by setup, will fetch in onMounted')
    return
  }
  const [oldObjectType, oldId, oldMode, oldCreateMode, oldEditMode] = oldVal
  {
    const oldValid = !!(oldObjectType && oldId)
    const newValid = !!(newObjectType && newId)

    // [FIX 2026-06-18] 记录 watch 触发前 data 引用，用于 add 模式保护
    const _dataBeforeWatch = data.value
    const _isAddRoute = effectiveMode.value === 'add' || newId === 'new'

    if (oldValid && !newValid) {
      // 场景：用户在 app 顶部 tab 切走 (route 变化导致 objectType/id 变 undefined)
      // → 保留所有状态，等待 onActivated 时恢复
      console.debug('[DetailPage] watch (route left): preserve state, internalEditing=', internalEditing.value, 'data keys:', _dataBeforeWatch ? Object.keys(_dataBeforeWatch).length : 0)
    } else if (newValid && (newObjectType !== oldObjectType || newId !== oldId)) {
      // [FIX 2026-06-22] 场景：切换到不同对象 → 视觉"无缝切换" + 修复"新 data 不拉"bug
      // 原代码 BUG:
      //   1) entityMeta=null → 字段定义瞬间清空 (UI 闪烁)
      //   2) watch 不调 fetchData + onMounted 不重跑 (keep-alive 缓存) + onActivated
      //      data!=null 不跑 → 新 objectType 的 data 永远不更新 (用户看到旧 data)
      // 新行为:
      //   1) metaLoaded=false → loadEntityMeta 强制重跑 (line 303 检查) → 拉新 meta
      //   2) **不**重置 entityMeta → 旧字段定义保留显示, 视觉上不闪
      //   3) **不**清空 data → 旧 data 保留 (loading 圈期间), 视觉上不闪
      //   4) loading=true + 显式 fetchData() 拉新 data (原代码没有这一步是 bug)
      // 视觉上: 用户看到的是 "旧页面 (loading 圈) → 新页面", 没有"清空一刹那"
      // 已知 trade-off: 100-300ms 内可见旧 fields + 旧 data, 视觉上像"卡住", 接受
      metaLoaded.value = false
      internalEditing.value = effectiveMode.value === 'add' || effectiveMode.value === 'edit'
      loading.value = true
      // 显式拉新 data（原代码不调，导致切到不同 objectType 时 data 不更新）
      // [FIX] data.value 暂不清空, 等 fetchData 完成再覆盖 → 视觉上保留旧 data (loading 圈)
      fetchData()
      console.debug('[DetailPage] watch (new object, smooth-switch): metaLoaded=false, keep entityMeta+data, set loading=true, fetchData() called, internalEditing=', internalEditing.value, 'data keys:', _dataBeforeWatch ? Object.keys(_dataBeforeWatch).length : 0)
    } else {
      // 场景：同一对象 mode/createMode/editMode 变化
      //   - effectiveMode 变 'add'/'edit' → 进入编辑态
      //   - effectiveMode 变 'view' → 保留 internalEditing
      if (effectiveMode.value === 'add' || effectiveMode.value === 'edit') {
        internalEditing.value = true
      }
      console.debug('[DetailPage] watch (same object, mode change): internalEditing=', internalEditing.value, 'data keys:', _dataBeforeWatch ? Object.keys(_dataBeforeWatch).length : 0)
    }

    if (effectiveMode.value === 'add') {
      // [FIX 2026-06-18] add 模式保护：data 是用户已填的，**永远不应该**被 watch 清空。
      //   真正"add 模式初始化 data={}" 只在 onMounted 首次跑一次。
      //   之后所有 watch 触发（无论原因）都保留 data。
      //
      //   旧 BUG：切到 app 顶部 tab 再切回，data 会被清空。
      //   可能的触发源：
      //     1) props.mode 抖动（已用 lastValidMode 缓存，理论上不会）
      //     2) props.id 抖动（已用 lastValidId 缓存）
      //     3) 子组件/parent 的 watch 链式触发
      //     4) useVersionContext / useFormCascade 等 composable 的副作用
      //   不管原因是什么，add 模式下 data 必须是 user-managed，唯一清空点是 onMounted。
      //
      //   修复：检查"是否首次 mount + add 模式"：
      //     - 首次 mount: data 之前是 null（setup 初始化）→ 走 onMounted 的初始化
      //     - 后续 watch: data 已有用户输入 → 保留
      //
      //   简化判断：只有当 data 引用变了（或之前不是对象）才允许清空。
      //   这里用最稳的判断：data 已经初始化过（非 null），就不动它。
      if (data.value === null) {
        // 首次 add 模式（onMounted 还没跑，但 watch 立即触发）：初始化空 data
        data.value = {}
        if (selectedVersionId.value) {
          data.value.version_id = selectedVersionId.value
          data.value.version_id_display = selectedVersion.value?.name || ''
        }
        loading.value = false
        console.debug('[DetailPage] watch (add mode, first init): set data={}')
      } else {
        // add 模式 + data 已存在：保留用户输入
        console.debug('[DetailPage] watch (add mode, preserve): data keys=', Object.keys(data.value).length, '_dataBeforeWatch ref:', _dataBeforeWatch === data.value)
      }
    } else if (oldValid && newValid) {
      // 同一对象内的 mode 变化（如 view→edit）：不重新 fetch，避免丢失未保存编辑
      // 真正"切到不同对象"已经走 newValid && newObjectType!==oldObjectType 分支，会在 onMounted 后由 onActivated 刷新
    } else if (newValid) {
      // 从切走状态切回：重新 fetch 最新数据
      fetchData()
    }
    if (newValid) {
      loadEntityMeta()
    }
  }
}, { immediate: true })

watch(selectedVersionId, () => {
  if ((effectiveMode.value === 'add' || props.id === 'new') && selectedVersionId.value && !data.value.version_id) {
    data.value.version_id = selectedVersionId.value
    data.value.version_id_display = selectedVersion.value?.name || ''
  }
})

async function fetchData(options = {}) {
  if (props.mode === 'add' || props.id === 'new' || !props.id) {
    // [FIX 2026-06-18] add 模式保护：fetchData 永远不覆盖已有 data。
    //   原 BUG：watch 在某种情况下会触发 fetchData()（如切走切回），
    //   旧代码直接 data.value = {} 清空用户已填字段。
    //   修复：只有当 data 未初始化（null）时才清空。
    if (data.value === null) {
      data.value = {}
    } else {
      console.debug('[DetailPage] fetchData (add mode, preserve): data keys=', Object.keys(data.value).length)
    }
    loading.value = false
    return
  }
  
  loading.value = true
  error.value = null

  try {
    console.debug('[DetailPage] fetchData, objectType:', props.objectType, 'id:', props.id)
    const result = await boService.read(props.objectType, props.id, options)
    if (result.success) {
      data.value = result.data
      // [FIX 2026-06-29] 更新对象名 (用于 drawer 标题)
      updateObjectName(result.data)
      emit('loaded', result.data)
    } else {
      // [FIX 2026-06-14] 把 httpStatus/code 也带上, 让 403/404 等更明确
      //   之前只显示 result.message, 如果 server 返 403 body 没 message 就只有 "加载数据失败"
      const status = result.httpStatus
      const statusText = status ? ` [HTTP ${status}]` : ''
      const code = result.code ? ` (${result.code})` : ''
      const detailMsg = `${result.message || '加载数据失败'}${statusText}${code}`
      error.value = detailMsg
      // [FIX 2026-06-14] 同步触发右上角弹窗 (NotificationContainer)
      //   原因: drawer 的 inline dp-error 在某些 race (transition/keep-alive) 下可能不渲染,
      //   用户在 Network 看到 403 但 UI 静默. 弹窗是 Teleport 到 body, 必然可见.
      //   4s 比默认 3s 长一些, 让用户有时间阅读含 HTTP code 的消息.
      message.error(detailMsg, 4000)
    }
  } catch (e) {
    console.error('DetailPage fetchData error:', e)
    error.value = '加载详情数据失败，请稍后重试'
    message.loadFailed('详情')
  } finally {
    loading.value = false
  }
}

async function handleRefresh(payload = {}) {
  console.debug('[DetailPage] handleRefresh called, payload:', payload)
  
  const hasDirectUpdate = payload && payload.newStatus != null && payload.newStatus !== undefined && payload.stateField && data.value
  console.debug('[DetailPage] hasDirectUpdate:', hasDirectUpdate)
  
  if (hasDirectUpdate) {
    console.debug('[DetailPage] Updating status directly:', payload.stateField, '=', payload.newStatus)
    data.value = { ...data.value, [payload.stateField]: payload.newStatus }
    console.debug('[DetailPage] dataStatus after direct update:', dataStatus.value)
  } else {
    console.debug('[DetailPage] Fetching fresh data (forceRefresh)')
    await fetchData({ forceRefresh: true })
    console.debug('[DetailPage] after fetchData, dataStatus:', dataStatus.value)
  }
}

function handleClose() {
  internalEditing.value = false
  emit('update:modelValue', false)
  emit('close')
}

function handleTabChange(tabKey) {
}

function handleFieldUpdate({ key, value }) {
  if (data.value) {
    data.value = { ...data.value, [key]: value }
  }
  // [R23 2026-07-24] service_module_id 变化 → 自动回填 domain_id / sub_domain_id
  //   业务背景: 详情页服务模块是唯一可选字段, 领域/子领域作为派生 readonly 展示
  if (key === 'service_module_id' && value && value !== '') {
    syncDerivedHierarchyFields(value)
  } else if (key === 'service_module_id' && (!value || value === '')) {
    clearDerivedHierarchyFields()
  }
  // [R21 2026-07-24] tree picker 层级入口字段: 选择后自动回填祖先字段
  //   sub_domain_id (service_module 详情页) → 回填 domain_id
  //   source_bo_id (relationship 详情页) → 回填 source_service_module_id / source_sub_domain_id / source_domain_id
  //   target_bo_id (relationship 详情页) → 回填 target_service_module_id / target_sub_domain_id / target_domain_id
  else if ((key === 'sub_domain_id' || key === 'source_bo_id' || key === 'target_bo_id') && value && value !== '') {
    syncHierarchyAncestors(key, value)
  } else if ((key === 'sub_domain_id' || key === 'source_bo_id' || key === 'target_bo_id') && (!value || value === '')) {
    clearHierarchyAncestors(key)
  }
}

// [R27 2026-07-24] out-mapping 处理 (例如: 选服务模块时自动带出 code 字段)
function handleOutMapping(updates) {
  console.debug('[R27 out-mapping]', updates)
  if (!data.value || !updates) return
  // 检查 out-mapping 后的值是否与当前 data 一致, 避免无限循环
  let changed = false
  const newData = { ...data.value }
  for (const [k, v] of Object.entries(updates)) {
    if (newData[k] !== v) {
      newData[k] = v
      changed = true
    }
  }
  if (changed) {
    data.value = newData
  }
}

// [R23 2026-07-24] 从 service_module 的 resolve 响应中拿 ancestor_ids,
//   回填到 domain_id / sub_domain_id (并同步 _display, 保持 UI 显示文本)
//   数据源: 后端 /api/v2/value-help/bo/service_module/resolve?value=xxx
//   响应: { value, display, code, ancestor_path, ancestor_ids: { sub_domain, domain, version } }
async function syncDerivedHierarchyFields(serviceModuleId) {
  // [R25 2026-07-24] 设置标志: 阻止 watchParentChanges 在此期间清空下游字段
  isSyncingDerived.value = true
  try {
    const resp = await fetch(
      `/api/v2/value-help/bo/service_module/resolve?value=${encodeURIComponent(serviceModuleId)}`,
      { credentials: 'include' }
    )
    if (!resp.ok) {
      console.warn('[R23 sync] resolve failed status=', resp.status)
      return
    }
    const json = await resp.json()
    if (!json.success || !json.data) return
    const ids = json.data.ancestor_ids || {}
    const names = json.data.ancestor_names || {}
    const display = json.data.display || ''
    const code = json.data.code || ''
    if (!data.value) {
      console.warn('[R23 sync] data.value is null, abort')
      return
    }
    const updates = { ...data.value }
    let changed = false
    // service_module 自身: 同步 display 字段
    updates.service_module_name = display
    updates.service_module_code = code
    updates.service_module_id_display = code ? `${code} - ${display}` : display
    changed = true
    // [R24 2026-07-24] 派生字段: 一次性从 ancestor_names 拿 display (避免多次异步 resolve)
    if (ids.sub_domain != null && updates.sub_domain_id !== ids.sub_domain) {
      updates.sub_domain_id = ids.sub_domain
      updates.sub_domain_id_display = names.sub_domain || `#${ids.sub_domain}`
      changed = true
    }
    if (ids.domain != null && updates.domain_id !== ids.domain) {
      updates.domain_id = ids.domain
      updates.domain_id_display = names.domain || `#${ids.domain}`
      changed = true
    }
    if (changed) {
      data.value = updates
    }
    // [R25] 等待 watch flush 完成后再清除标志, 防止异步 watch 在此之后触发清空
    await nextTick()
  } catch (e) {
    // 静默失败: 用户已经看到 service_module 选中, 不强制打断
    console.warn('[DetailPage] syncDerivedHierarchyFields failed:', e)
  } finally {
    isSyncingDerived.value = false
  }
}

function clearDerivedHierarchyFields() {
  if (!data.value) return
  data.value = {
    ...data.value,
    domain_id: null,
    sub_domain_id: null,
    domain_id_display: '',
    sub_domain_id_display: '',
  }
}

// [R21 2026-07-24] tree picker 层级入口字段的祖先回填映射
//   key → { target_bo, prefix, fields: [{id_field, display_field, ancestor_key}] }
//   target_bo: 用于调用 resolve API 的维度名
//   prefix: relationship 双端字段前缀 (source/target), 单端为空
//   fields: 需要回填的祖先字段列表 (id_field = 数据字段, display_field = 展示字段, ancestor_key = ancestor_ids 中的 key)
const HIERARCHY_ENTRY_MAP = {
  sub_domain_id: {
    target_bo: 'sub_domain',
    prefix: '',
    fields: [
      { id_field: 'domain_id', display_field: 'domain_id_display', ancestor_key: 'domain' },
    ],
  },
  source_bo_id: {
    target_bo: 'business_object',
    prefix: 'source_',
    fields: [
      { id_field: 'source_service_module_id', display_field: 'source_service_module_id_display', ancestor_key: 'service_module' },
      { id_field: 'source_sub_domain_id', display_field: 'source_sub_domain_id_display', ancestor_key: 'sub_domain' },
      { id_field: 'source_domain_id', display_field: 'source_domain_id_display', ancestor_key: 'domain' },
    ],
  },
  target_bo_id: {
    target_bo: 'business_object',
    prefix: 'target_',
    fields: [
      { id_field: 'target_service_module_id', display_field: 'target_service_module_id_display', ancestor_key: 'service_module' },
      { id_field: 'target_sub_domain_id', display_field: 'target_sub_domain_id_display', ancestor_key: 'sub_domain' },
      { id_field: 'target_domain_id', display_field: 'target_domain_id_display', ancestor_key: 'domain' },
    ],
  },
}

// [R21 2026-07-24] tree picker 选择后, 从后端 resolve 获取 ancestor_ids 并回填祖先字段
//   复用 /api/v2/value-help/bo/{target_bo}/resolve?value={id} 接口
//   响应: { value, display, code, ancestor_path, ancestor_ids: {domain, sub_domain, service_module, ...}, ancestor_names: {...} }
async function syncHierarchyAncestors(entryKey, entryValue) {
  const config = HIERARCHY_ENTRY_MAP[entryKey]
  if (!config) return
  isSyncingDerived.value = true
  try {
    const resp = await fetch(
      `/api/v2/value-help/bo/${config.target_bo}/resolve?value=${encodeURIComponent(entryValue)}`,
      { credentials: 'include' }
    )
    if (!resp.ok) {
      console.warn(`[R21 sync] resolve failed status=${resp.status} for ${entryKey}`)
      return
    }
    const json = await resp.json()
    if (!json.success || !json.data) return
    const ids = json.data.ancestor_ids || {}
    const names = json.data.ancestor_names || {}
    if (!data.value) return
    const updates = { ...data.value }
    let changed = false
    for (const f of config.fields) {
      const ancestorId = ids[f.ancestor_key]
      if (ancestorId != null && updates[f.id_field] !== ancestorId) {
        updates[f.id_field] = ancestorId
        updates[f.display_field] = names[f.ancestor_key] || `#${ancestorId}`
        changed = true
      }
    }
    if (changed) {
      data.value = updates
    }
    await nextTick()
  } catch (e) {
    console.warn(`[R21 sync] syncHierarchyAncestors failed for ${entryKey}:`, e)
  } finally {
    isSyncingDerived.value = false
  }
}

// [R21 2026-07-24] tree picker 清空后, 清除关联的祖先字段
function clearHierarchyAncestors(entryKey) {
  const config = HIERARCHY_ENTRY_MAP[entryKey]
  if (!config || !data.value) return
  const updates = { ...data.value }
  for (const f of config.fields) {
    updates[f.id_field] = null
    updates[f.display_field] = ''
  }
  data.value = updates
}

function handleFieldDisplayUpdate({ key, displayValue }) {
  // 同步更新 _display 字段，让 ValueHelpField 在重新挂载时能拿到正确的 initial_options
  if (data.value) {
    data.value = { ...data.value, [`${key}_display`]: displayValue }
  }
}

const objectPageRef = ref(null)

// [2026-11-12] detail.actions 入参弹窗：声明 input_fields 的业务动作先收集参数
//   （如调整方向 / 放行原因），再随 source_doc_id 一起派发 BO Action。
const businessActionDialog = ref({
  visible: false, action: null, fields: [], values: {}, error: '', resolve: null
})

function openBusinessActionInputs(action) {
  const fields = action.inputFields || []
  const values = {}
  fields.forEach(field => {
    if (field.default !== undefined) values[field.field] = field.default
  })
  return new Promise(resolve => {
    businessActionDialog.value = {
      visible: true, action, fields, values, error: '', resolve
    }
  })
}

function closeBusinessActionInputs(result) {
  const resolve = businessActionDialog.value.resolve
  businessActionDialog.value = {
    visible: false, action: null, fields: [], values: {}, error: '', resolve: null
  }
  resolve?.(result)
}

function confirmBusinessActionInputs() {
  const state = businessActionDialog.value
  const missing = (state.fields || []).find(
    field => field.required && !String(state.values[field.field] ?? '').trim()
  )
  if (missing) {
    state.error = `请填写${missing.label || missing.field}`
    return
  }
  closeBusinessActionInputs({ ...state.values })
}

// [spec §13] 业务 Action 派发：YAML detail.actions 中声明 action 的按钮
//   → POST /api/v2/action/{actionId}，参数默认带 source_doc_id=当前对象 id。
async function runBusinessAction(action) {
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
    message.success(result.message || '操作成功')
    handleRefresh()
  } else {
    message.error(result?.message || '操作失败')
  }
}

async function handleObjectPageAction({ action }) {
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

// [P1 UI 2026-10-25] 子表自定义行操作（当前仅订单行 expand）
const expandDialogState = ref(null)
const returnDialogVisible = ref(false)

function handleRowAction({ action, row } = {}) {
  if (action?.key === 'expand') {
    expandDialogState.value = { visible: true, row }
  }
}

function handleExpandSuccess() {
  expandDialogState.value = null
  handleRefresh()
}

const SYSTEM_FIELDS = new Set([
  'id', 'type', 'created_at', 'updated_at', 'created_by', 'updated_by',
  'created_date', 'updated_date', 'created_user', 'updated_user',
  'tenant_id'
])

function isSystemField(fieldId) {
  return SYSTEM_FIELDS.has(fieldId.toLowerCase())
}

async function handleSave() {
  saving.value = true
  try {
    const isCreate = effectiveMode.value === 'add' || props.id === 'new'

    let payload
    if (isCreate) {
      payload = {}
      const fieldDefs = computedFieldDefs.value
      for (const [key, value] of Object.entries(data.value)) {
        if (isSystemField(key)) continue
        // [FIX] 新建模式下：不过滤 readonly 字段，因为 parent_key/context_field 等
        // readonly_always 字段（如 version_id）在新建时必须提交。后端在 update 时
        // 才会做 readonly 校验。
        const def = fieldDefs[key]
        if (def?.immutable && !isCreate) continue
        if (key === 'can_delete' || key === 'relation_count') continue
        if (['version_name', 'domain_name', 'sub_domain_name', 'service_module_name'].includes(key)) continue
        payload[key] = value
      }
    } else {
      payload = {}
      const fieldDefs = computedFieldDefs.value
      for (const [key, value] of Object.entries(data.value)) {
        if (isSystemField(key)) continue
        const def = fieldDefs[key]
        if (def?.readonly || def?.immutable) continue
        if (!def?.editable) continue
        if (key === 'can_delete' || key === 'relation_count') continue
        payload[key] = value
      }
    }

    const hasChildChanges = objectPageRef.value?.hasChildUnsavedChanges?.()

    if (isCreate && hasChildChanges) {
      const children = objectPageRef.value.collectAllChildDraftCreates()
      const result = await boService.deepInsert(props.objectType, payload, children)

      if (result.success) {
        clearValidationErrors()
        crudMessage.created()
        internalEditing.value = false
        const savedData = result.data?.parent || result.data || {}
        data.value = savedData
        emit('saved', savedData)
        emit('created', savedData)
      } else {
        // [FR-005] 字段级错误落到对应输入框（message 仍保留汇总提示）
        applyValidationErrors(result)
        // [FIX 2026-06-14] 统一错误码 → 中文消息 (含 403 无权限场景),
        //   与 useCrudMessage 模型一致, 由 NotificationContainer 渲染 (z-index 9999, teleport to body),
        //   避免高 z-index modal/drawer 遮挡导致用户看不到反馈 (参见 PermissionConfigPanel 旧坑)。
        message.error(resolveFailureMessage(result, '创建失败'), 4000)
      }
      return
    }

    const result = isCreate
      ? await boService.create(props.objectType, payload)
      : await boService.update(props.objectType, props.id, payload)
    if (result.success) {
      clearValidationErrors()
      if (objectPageRef.value?.hasChildUnsavedChanges?.()) {
        try {
          await objectPageRef.value.saveAllChildMetaLists()
        } catch (childError) {
          console.error('[DetailPage] Child MetaList save error:', childError)
          message.warning('主要信息已保存，但部分关联数据保存失败，请刷新页面检查', 4000)
        }
      }

      // [FIX 2026-06-14] 改用 useCrudMessage 语义化反馈 (与 objectpage/useCrudMessage 一致)
      if (isCreate) {
        crudMessage.created()
      } else {
        crudMessage.saved()
      }
      internalEditing.value = false
      if (!isCreate && props.id) {
        try {
          const refreshResult = await boService.read(props.objectType, props.id, { forceRefresh: true })
          if (refreshResult.success && refreshResult.data) {
            data.value = refreshResult.data
            emit('saved', refreshResult.data)
          } else {
            data.value = result.data || data.value
            emit('saved', result.data)
          }
        } catch {
          data.value = result.data || data.value
          emit('saved', result.data)
        }
      } else {
        data.value = result.data || data.value
        emit('saved', result.data)
        if (isCreate) {
          emit('created', result.data)
        }
      }
    } else {
      // [FR-005] 校验失败时把 errors[] 映射到字段
      applyValidationErrors(result)
      // [FIX 2026-06-14] 同上, 走统一消息解析 (403 → "您没有权限执行此操作")
      message.error(resolveFailureMessage(result, isCreate ? '创建失败' : '保存失败'), 4000)
    }
  } catch (e) {
    console.error('[DetailPage] Save error:', e)
    // [FIX 2026-06-14] 兜底也用 useCrudMessage.error 提取 err.message (例如网络层抛出的 Error)
    crudMessage.error('保存请求失败', e)
  } finally {
    saving.value = false
  }
}

async function handleDelete() {
  try {
    const { ElMessageBox } = await import('element-plus')
    await ElMessageBox.confirm(
      '确定要删除此记录吗？此操作不可恢复。',
      '确认删除',
      { confirmButtonText: '确定删除', cancelButtonText: '取消', type: 'warning' }
    )

    const result = await boService.delete(props.objectType, props.id)
    if (result.success) {
      message.deleted('记录')
      emit('delete')
      handleClose()
    } else {
      message.error(result.message || '删除失败，请稍后重试')
    }
  } catch (e) {
    if (e !== 'cancel') {
      message.error('删除请求失败，请检查网络后重试')
    }
  }
}

defineExpose({
  get visibleActions() { return objectPageRef.value?.visibleActions },
  internalEditing,
  handleObjectPageAction,
  handleRefresh
})

// [v70 2026-08-28] 权限体检弹窗状态（角色 object validation action）
const showAuditDialog = ref(false)
</script>

<style scoped lang="scss">
.detail-page {
  /* [FIX 2026-06-20] flex:1 替代 height:100% */
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.dp-loading,
.dp-error,
.dp-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--spacing-sm);
  padding: 60px var(--spacing-lg);
  color: var(--color-text-secondary);
  font-size: 14px;

  p {
    margin: 0;
    color: var(--color-text-tertiary);
  }
}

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

/* [2026-10-21 自解释说明] 「这是什么」说明横幅：中性底 + 左侧信息图标，
   不抢主内容焦点，但一眼可读。 */
.dp-self-note {
  display: flex;
  align-items: flex-start;
  gap: var(--spacing-sm);
  margin: 0 var(--spacing-md) var(--spacing-sm);
  padding: var(--spacing-sm) var(--spacing-md);
  border-radius: var(--radius-sm, 6px);
  background: var(--color-bg-secondary, var(--color-fill-2, #f4f6f8));
  color: var(--color-text-secondary);
  font-size: 13px;
  line-height: 1.6;

  span {
    min-width: 0;
  }
}

.dp-content {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.dp-loading-inline {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
  padding: var(--spacing-md);
  color: var(--color-text-secondary);
  font-size: 13px;
}

/* [单据流 2026-11-08] 平台级追溯面板容器 */
.dp-doc-flow {
  margin: var(--spacing-md);
  padding: var(--spacing-md);
  border: 1px solid var(--color-border-light, var(--el-border-color-lighter));
  border-radius: var(--radius-sm, 6px);
}

.dp-doc-flow__title {
  margin: 0 0 var(--spacing-sm);
  font-size: 14px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.spin {
  animation: spin 1s linear infinite;
}

@keyframes spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}
</style>
