import { computed, inject, onMounted, ref, unref, watch } from 'vue'
import { objectTypeService } from '@/services/meta/objectTypeService'
import { fetchDocFlowCapabilities, fetchEffectiveRules } from '@/services/domain/X1/docFlowService'
import { useTenantStore } from '@/stores/tenantStore'
import { buildDetailSections } from './detailSections'
import { buildDetailFieldDefs } from './detailFieldDefs'

// 详情页只读派生视图：标题/状态/字段定义/动作/分区/单据流。
// 由 useDetailPage 组合调用，保持与原 DetailPage.vue 相同的计算口径。
export function useDetailPageView({
  props,
  authStore,
  entityMeta,
  effectiveMode,
  data,
  internalEditing,
  objectName
}) {
  // [v1.7 2026-11-07] 规则推导分区元数据：BO YAML 的 ui_view_config.detail.rule_trace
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

  // [S9-5 U2-04] 改用有效规则契约（租户覆盖优先），并在租户切换后重拉；
  //   不再用 listRules 做「首规则」查找。
  const docFlowCapabilities = ref({
    adjust_write: false,
    blocked_reason: '当前环境未开启单据流调整写操作（由后端能力/权限控制），仅提供只读预览。',
    allowed_rule_ids: [],
    allowed_edge_kinds: [],
    rules: [],
  })

  async function loadDocFlowRules() {
    try {
      const data = await fetchEffectiveRules({})
      docFlowRules.value = data?.rules || []
    } catch (error) {
      docFlowRules.value = []
    }
  }

  // [Q-T3] 调整写能力由后端只读 capabilities 统一判定，前端不自行推导权限
  async function loadDocFlowCapabilities() {
    try {
      if (typeof fetchDocFlowCapabilities !== 'function') throw new Error('capability unavailable')
      const data = await fetchDocFlowCapabilities({
        bo: props.objectType,
        id: props.id,
      })
      docFlowCapabilities.value = {
        adjust_write: data?.adjust_write === true,
        blocked_reason: data?.blocked_reason || '',
        allowed_rule_ids: data?.allowed_rule_ids || [],
        allowed_edge_kinds: data?.allowed_edge_kinds || [],
        rules: data?.rules || [],
      }
    } catch (error) {
      docFlowCapabilities.value = {
        adjust_write: false,
        blocked_reason: '当前环境未开启单据流调整写操作（由后端能力/权限控制），仅提供只读预览。',
        allowed_rule_ids: [],
        allowed_edge_kinds: [],
        rules: [],
      }
    }
  }

  function loadDocFlowContext() {
    return Promise.allSettled([loadDocFlowRules(), loadDocFlowCapabilities()])
  }

  onMounted(loadDocFlowContext)

  try {
    const tenantStore = useTenantStore()
    watch(
      () => [tenantStore.currentTenantId, tenantStore.bootstrapVersion],
      () => { loadDocFlowContext() }
    )
  } catch (_) {
    // 无 active Pinia 的独立单测忽略租户监听
  }

  const docFlowWriteEnabled = computed(() => (
    docFlowMatched.value && docFlowCapabilities.value?.adjust_write === true
  ))
  const docFlowWriteDisabledReason = computed(() => {
    if (!docFlowMatched.value) return ''
    const reason = docFlowCapabilities.value?.blocked_reason
    if (reason) return reason
    if (!docFlowCapabilities.value?.adjust_write) {
      return '当前环境未开启单据流调整写操作（由后端能力/权限控制），仅提供只读预览。'
    }
    return ''
  })
  const docFlowAllowedRuleIds = computed(() => (
    docFlowCapabilities.value?.allowed_rule_ids || []
  ))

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

  // [OM-UI-P3 2026-12-19] 运行时开关驱动的字段只读（由外层页面 provide，未提供时为空策略）
  const runtimeReadonlyPolicy = inject('runtimeReadonlyPolicy', null)
  const runtimeReadonlyFields = computed(() => {
    const policy = unref(runtimeReadonlyPolicy) || {}
    return policy[props.objectType] || {}
  })

  // [OM-UI-P3] 开关关闭时的兼容提示（声明文案，非只读）
  const runtimeHintPolicy = inject('runtimeFieldHints', null)
  const runtimeFieldHints = computed(() => {
    const policy = unref(runtimeHintPolicy) || {}
    return policy[props.objectType] || {}
  })

  const computedFieldDefs = computed(() => buildDetailFieldDefs({
    entityMeta: entityMeta.value,
    effectiveMode: effectiveMode.value,
    id: props.id,
    runtimeReadonly: runtimeReadonlyFields.value,
    runtimeHints: runtimeFieldHints.value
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

  const SYSTEM_FIELDS = new Set([
    'id', 'type', 'created_at', 'updated_at', 'created_by', 'updated_by',
    'created_date', 'updated_date', 'created_user', 'updated_user',
    'tenant_id'
  ])

  function isSystemField(fieldId) {
    return SYSTEM_FIELDS.has(fieldId.toLowerCase())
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

  return {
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
    computedSections,
    isSystemField
  }
}