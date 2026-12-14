<template>
  <div class="meta-resource-page">
    <!-- 指标条：只声明取值来源 list.stats，字段与标题全部由后端聚合与标签提供 -->
    <div v-if="statsConfig && statsData" class="stats">
      <div v-for="item in statItems" :key="item.value ?? item.label" class="stat">
        <span class="stat-label">{{ item.label || item.value }}</span>
        <b class="stat-value">{{ item.count }}</b>
      </div>
      <!-- [N1a 2026-12-14] 声明 list.stats.metrics 时由元数据渲染；未声明保持历史硬编码（零回归） -->
      <template v-if="declaredMetrics.length">
        <div v-for="metric in metricCards" :key="metric.key" class="stat">
          <span class="stat-label" :title="metric.title || ''">{{ metric.label }}</span>
          <b class="stat-value">{{ statsData[metric.key] }}</b>
        </div>
        <template v-if="metricHintText">
          <span class="spacer" />
          <span class="hint">{{ metricHintText }}</span>
        </template>
      </template>
      <template v-else>
        <div v-if="statsData.retry_exhausted !== undefined" class="stat">
          <span class="stat-label" title="status=failed 且无下次重试：重试预算已耗尽（终态）">重试耗尽</span>
          <b class="stat-value">{{ statsData.retry_exhausted }}</b>
        </div>
        <span class="spacer" />
        <span class="hint">
          共 {{ statsData.total }} 条
          <template v-if="statsData.retryable !== undefined"> · 可重试 {{ statsData.retryable }} 条</template>
          <template v-if="statsData.avg_latency_ms !== null && statsData.avg_latency_ms !== undefined">
            · 平均投递耗时 {{ statsData.avg_latency_ms }}ms
          </template>
        </span>
      </template>
    </div>

    <!-- [K10e 2026-11-20] 预设队列：声明 list.queues 后生效；$current_user 替换为登录用户 -->
    <div v-if="queueOptions.length" class="queue-bar">
      <AppButton
        v-for="queue in queueOptions"
        :key="queue.id"
        size="sm"
        :variant="activeQueue === queue.id ? 'primary' : 'ghost'"
        @click="applyQueue(queue)"
      >
        {{ queue.label }}
      </AppButton>
    </div>

    <!-- 列 / 筛选 / 徽标 / 工具栏动作全部由 ui-meta 驱动；本组件只负责
         数据源（list.data_source）、行动作与通用表单抽屉 -->
    <MetaListPage
      v-if="ready"
      ref="listRef"
      :object-type="objectType"
      :view-name="effectiveView"
      :options="listOptions"
      :enable-detail="false"
      :cell-renderers="true"
      :enable-auto-crud="false"
      @toolbar-action="onToolbarAction"
    >
      <template v-if="$slots.toolbar" #toolbar="scope">
        <slot name="toolbar" v-bind="scope" />
      </template>

      <template #cell-actions="{ row }">
        <div class="row-actions">
          <AppButton
            v-for="action in rowActionsFor(row)"
            :key="action.id || action.label"
            variant="ghost"
            size="sm"
            :disabled="!isActionEnabled(action, row)"
            :loading="busyKey === actionKey(action, row) || !!actionLoading?.(action, row)"
            @click="executeAction(action, row)"
          >
            {{ action.label }}
          </AppButton>
        </div>
      </template>
    </MetaListPage>

    <!-- 通用表单抽屉：字段 / 默认值 / 下拉取值域来自 ui-meta.form，动作的
         dialog=form 声明决定由哪个按钮打开、保存时复用同一份 http 声明 -->
    <Drawer v-model="dialog.visible" :title="dialogTitle" width="560px">
      <MetaForm ref="formRef" v-model="formModel" :fields="formFields" layout="vertical" />
      <p v-if="formHint" class="form-hint">{{ formHint }}</p>
      <template #footer>
        <div class="footer-actions">
          <AppButton variant="secondary" @click="dialog.visible = false">取消</AppButton>
          <AppButton variant="primary" :loading="saving" @click="submitForm">保存</AppButton>
        </div>
      </template>
    </Drawer>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import AppButton from '@/components/ui/AppButton'
import Drawer from '@/components/ui/Drawer'
import MetaForm from './MetaForm.vue'
import { MetaListPage } from './MetaListPage'
import { useMessage } from '@/composables/useMessage'
import { useAuthStore } from '@/stores/authStore'
import { metaService } from '@/services/meta/metaService'
import {
  buildFetcher, emptyFormModel, fetchStats, formModelFromRow, isActionEnabled,
  isActionVisible, payloadFromForm, runAction, toFormControls, warnOnce,
} from '@/services/meta/metaResourceService'
// [N1a] 指标条声明选择器：未声明 metrics 时返回空集合，模板回落历史硬编码
import { buildHintText, pickCardMetrics } from '@/utils/resourceStats'

defineOptions({ name: 'MetaResourcePage' })

const props = defineProps({
  objectType: {
    type: String,
    required: true,
  },
  /** 页面级额外查询参数（前端参数名），经 data_source.params_map 映射 */
  extraParams: {
    type: Object,
    default: () => ({}),
  },
  /** 需要页面自行处理的动作 id：命中后只 emit(row-action)，不执行通用 http */
  customActions: {
    type: Array,
    default: () => [],
  },
  /** 通用表单抽屉底部提示（如密钥只接受引用） */
  formHint: {
    type: String,
    default: '',
  },
  /** 页面自行处理动作时的按钮 loading：(action, row) => boolean */
  actionLoading: {
    type: Function,
    default: null,
  },
  /** [M0] YAML variants 视图名；空时回退 route.meta.integrationResource.view */
  view: {
    type: String,
    default: '',
  },
})

const route = useRoute()
const effectiveView = computed(
  () => props.view || route.meta?.integrationResource?.view || '',
)

const emit = defineEmits(['row-action'])

const toast = useMessage()
const authStore = useAuthStore()
const listRef = ref(null)
const formRef = ref(null)

const uiMeta = ref(null)
const ready = ref(false)

const busyKey = ref('')
const saving = ref(false)

const statsConfig = computed(() => uiMeta.value?.list?.stats || null)
const statsData = ref(null)
const statItems = computed(() => statsData.value?.items || [])
// [N1a] 指标条：声明 stats.metrics 时由元数据决定卡片与补充说明，未声明则为空（走历史渲染）
const declaredMetrics = computed(() => {
  const metrics = uiMeta.value?.list?.stats?.metrics
  return Array.isArray(metrics) ? metrics : []
})
const metricCards = computed(() => pickCardMetrics(declaredMetrics.value, statsData.value))
const metricHintText = computed(() => buildHintText(declaredMetrics.value, statsData.value))
const rowActions = computed(() => (uiMeta.value?.list?.actions || []).filter(
  (action) => (action.position || 'row') === 'row',
))
const metaFields = computed(() => uiMeta.value?.form?.fields || [])

// [M0] 行动作按 visible_when / roles 隐藏（后端仍鉴权；未知声明 warnOnce）
function rowActionsFor(row) {
  return rowActions.value.filter((action) => isActionVisible(action, row))
}

const listOptions = computed(() => {
  const dataSource = uiMeta.value?.list?.data_source
  const options = { autoLoad: true, pageSize: 20 }
  if (dataSource) {
    options.fetcher = buildFetcher(dataSource, () => props.extraParams)
  }
  // [K10e 2026-11-20] 行标记样式：后端注入 _markers（overdue / held）
  options.rowClassName = ({ row }) => {
    const markers = row?._markers || {}
    return [
      markers.overdue ? 'row-overdue' : '',
      markers.held ? 'row-held' : '',
    ].filter(Boolean).join(' ')
  }
  return options
})

// [K10e 2026-11-20] 预设队列（list.queues）：选中后把 filter 写入上下文过滤。
const queueOptions = computed(() => uiMeta.value?.list?.queues || [])
const activeQueue = ref('all')

function resolveQueueFilter(filter) {
  const resolved = {}
  Object.entries(filter || {}).forEach(([key, value]) => {
    resolved[key] = value === '$current_user'
      ? (authStore.user?.id ?? authStore.user?.user_id ?? '')
      : value
  })
  return resolved
}

function applyQueue(queue) {
  activeQueue.value = queue.id
  const filter = resolveQueueFilter(queue.filter)
  if (Object.keys(filter).length && Object.values(filter).some((v) => v === '')) {
    toast.warning?.('无法获取当前用户，队列不可用')
    return
  }
  listRef.value?.setContextFilters?.(filter)
  listRef.value?.refresh?.()
}

// ---------------- 通用表单抽屉 ----------------
const dialog = reactive({
  visible: false,
  mode: 'create',
  action: null,
  row: null,
})
const formModel = ref({})

/**
 * [K10a 2026-11-20] 表单弹窗字段：动作可用 dialog_fields 声明子集，
 * 未声明时沿用对象 form.fields 全量（保持既有行为）。
 */
function dialogMetaFields() {
  const allowed = dialog.action?.dialog_fields
  if (!Array.isArray(allowed) || !allowed.length) return metaFields.value
  const keys = new Set(allowed)
  // ui-meta form 字段以 key 为标识（兼容 id/field 两种别名）
  return metaFields.value.filter(
    (field) => keys.has(field.key || field.id || field.field),
  )
}

const formFields = computed(() => toFormControls(dialogMetaFields(), {
  editing: dialog.mode === 'edit',
  model: formModel.value,
  policies: uiMeta.value?.field_policies || {},
}))

const dialogTitle = computed(() => {
  const action = dialog.action
  if (!action) return ''
  const label = uiMeta.value?.label || ''
  return action.id === 'create' ? (action.label || '新建') : `${action.label || '编辑'}${label}`
})

function openForm(action, row) {
  dialog.action = action
  dialog.row = row
  dialog.mode = action.id === 'create' ? 'create' : 'edit'
  const fields = dialogMetaFields()
  formModel.value = dialog.mode === 'create'
    ? emptyFormModel(fields)
    : formModelFromRow(fields, row)
  dialog.visible = true
}

async function submitForm() {
  const valid = formRef.value?.validateAll ? formRef.value.validateAll() : true
  if (valid === false) return

  let payload
  try {
    payload = payloadFromForm(dialogMetaFields(), formModel.value, {
      editing: dialog.mode === 'edit',
    })
  } catch (error) {
    toast.error(error.message)
    return
  }

  saving.value = true
  try {
    const result = await runAction(dialog.action, { row: dialog.row, body: payload })
    if (!result.ok) {
      toast.error(result.message || '保存失败')
      return
    }
    toast.success(result.message || '已保存')
    dialog.visible = false
    await refresh()
  } finally {
    saving.value = false
  }
}

// ---------------- 动作执行 ----------------
function actionKey(action, row) {
  return `${action.id || action.label}:${row?.id ?? ''}`
}

async function executeAction(action, row) {
  // 先广播，页面可自行处理复合视图（如批次下钻抽屉）
  emit('row-action', { action, row })

  if (action.dialog === 'form') {
    openForm(action, row)
    return
  }
  if (!action.http) return
  if (props.customActions.includes(action.id)) return

  busyKey.value = actionKey(action, row)
  try {
    const result = await runAction(action, { row })
    if (result.canceled || result.skip) return
    if (!result.ok) {
      toast.error(result.message || '操作失败')
      return
    }
    toast.success(result.message || `${action.label || '操作'}成功`)
    if (action.refresh) await refresh()
  } finally {
    busyKey.value = ''
  }
}

function onToolbarAction(action) {
  const raw = (uiMeta.value?.list?.actions || []).find(
    (item) => (item.id || item.label) === action.key,
  )
  if (!raw) {
    // [M0] 未声明的动作不静默：同一对象只告警一次
    warnOnce(props.objectType, 'UNKNOWN_ACTION', `工具栏动作未在 ui-meta 声明: ${action.key}`)
    return
  }
  executeAction(raw, null)
}

// ---------------- 数据加载 ----------------
async function loadStats() {
  if (!statsConfig.value) return
  try {
    const data = await fetchStats(statsConfig.value)
    if (data) statsData.value = data
  } catch {
    // 指标条失败不影响列表主体
  }
}

async function refresh() {
  await listRef.value?.refresh?.()
  await loadStats()
}

onMounted(async () => {
  try {
    uiMeta.value = await metaService.getUiMeta(props.objectType, {
      view: effectiveView.value || null,
    })
  } catch {
    toast.error('页面元数据加载失败')
  } finally {
    ready.value = true
    loadStats()
  }
})

defineExpose({ refresh, listRef })
</script>

<style scoped>
.stats {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 12px;
  border: 1px solid var(--border-color, #eef0f3);
  border-radius: 6px;
  background: var(--bg-subtle, #f9fafb);
  min-width: 78px;
}
.stat-label { font-size: 12px; color: var(--text-secondary, #6b7280); }
.stat-value { font-size: 16px; line-height: 1.2; }
.spacer { flex: 1; }
.hint { font-size: 12px; color: var(--text-secondary, #6b7280); }
.row-actions {
  display: flex;
  gap: 4px;
  justify-content: flex-end;
}
.form-hint {
  font-size: 12px;
  color: var(--text-secondary, #6b7280);
  margin: 12px 0 0;
}
.footer-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
/* [K10e 2026-11-20] 预设队列 + 行标记 */
.queue-bar {
  display: flex;
  gap: 6px;
  margin-bottom: 10px;
}
:deep(.row-overdue) td {
  background: #fff5f5;
}
:deep(.row-held) td {
  background: #fffbe6;
}
:deep(.row-overdue.row-held) td {
  background: #fff1f0;
}
</style>
