<template>
  <PageShell
    :title="pageTitle"
    :breadcrumbs="breadcrumbs"
    :show-back-button="true"
  >
    <template #title-bar-actions>
      <AppButton
        v-if="canEditLines"
        variant="secondary"
        data-test="ec-line-add"
        @click="openAddLine"
      >
        新增明细
      </AppButton>
      <AppButton
        v-if="canSubmit"
        variant="primary"
        data-test="ec-action-submit"
        :loading="acting === 'submit'"
        @click="handleSubmit"
      >
        提交评审
      </AppButton>
      <AppButton
        v-if="canApprove"
        variant="success"
        data-test="ec-action-approve"
        :loading="acting === 'approve'"
        @click="handleApprove"
      >
        批准
      </AppButton>
      <AppButton
        v-if="canReject"
        variant="danger"
        data-test="ec-action-reject"
        :loading="acting === 'reject'"
        @click="handleReject"
      >
        驳回
      </AppButton>
      <AppButton
        v-if="canApply"
        variant="warning"
        data-test="ec-action-apply"
        :loading="acting === 'apply'"
        @click="handleApply"
      >
        应用到生产 BOM
      </AppButton>
      <AppButton
        v-if="canCancel"
        variant="secondary"
        data-test="ec-action-cancel"
        :loading="acting === 'cancel'"
        @click="handleCancel"
      >
        取消
      </AppButton>
    </template>

    <div class="ec-detail">
      <el-alert
        v-if="loadError"
        type="error"
        :closable="false"
        show-icon
        data-test="ec-detail-error"
        :title="loadError"
      />
      <el-alert
        v-if="actionMessage"
        type="success"
        :closable="false"
        show-icon
        data-test="ec-action-message"
        :title="actionMessage"
      />

      <AppCard :title="headerSection?.label">
        <el-descriptions
          v-if="change && headerFields.length"
          :column="headerSection?.columns || 2"
          border
          data-test="ec-header"
        >
          <el-descriptions-item
            v-for="field in headerFields"
            :key="field"
            :label="headerLabel(field)"
            :span="headerSpan(field)"
          >
            <el-tag
              v-if="field === 'status'"
              :type="statusTagType(change.status)"
              size="small"
            >
              {{ statusLabel(change.status) }}
            </el-tag>
            <template v-else-if="field === 'change_type'">
              {{ changeTypeLabel(change.change_type) }}
            </template>
            <template v-else-if="field === 'is_auto_apply'">
              <el-switch
                :model-value="autoApplyOn"
                data-test="ec-auto-apply-switch"
                :disabled="!canToggleAutoApply || acting === 'auto-apply'"
                @change="handleToggleAutoApply"
              />
              <span class="ec-auto-apply-hint">获批且到期后由计划任务自动应用</span>
            </template>
            <template v-else>{{ headerValue(field) }}</template>
          </el-descriptions-item>
        </el-descriptions>
        <span v-else data-test="ec-detail-empty">加载中…</span>
      </AppCard>

      <AppCard title="变更明细">
        <el-table
          v-loading="loading"
          :data="lines"
          row-key="id"
          border
          data-test="ec-lines-table"
        >
          <el-table-column prop="line_no" label="行号" width="70" />
          <el-table-column label="变更动作" width="100">
            <template #default="{ row }">
              <el-tag
                :type="lineTypeTagType(row.line_type)"
                size="small"
                effect="dark"
                data-test="ec-line-type"
              >
                {{ lineTypeLabel(row.line_type) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="组件物料" width="100">
            <template #default="{ row }">{{ row.component_item_id ?? '—' }}</template>
          </el-table-column>
          <el-table-column prop="match_key" label="匹配键" min-width="180" show-overflow-tooltip />
          <el-table-column label="旧用量" width="100">
            <template #default="{ row }">{{ fmt(row.old_qty_per) }}</template>
          </el-table-column>
          <el-table-column label="新用量" width="100">
            <template #default="{ row }">{{ fmt(row.new_qty_per) }}</template>
          </el-table-column>
          <el-table-column label="固定用量（旧 → 新）" width="160">
            <template #default="{ row }">
              {{ fmt(row.old_fixed_qty) }} → {{ fmt(row.new_fixed_qty) }}
            </template>
          </el-table-column>
          <el-table-column label="可选件（旧 → 新）" width="150">
            <template #default="{ row }">
              {{ optionalLabel(row.old_optional_flag) }} → {{ optionalLabel(row.new_optional_flag) }}
            </template>
          </el-table-column>
          <el-table-column label="旧失效日" width="120">
            <template #default="{ row }">{{ fmt(row.old_valid_to) }}</template>
          </el-table-column>
          <el-table-column label="新失效日" width="120">
            <template #default="{ row }">{{ fmt(row.new_valid_to) }}</template>
          </el-table-column>
          <el-table-column label="目标结构" width="100">
            <template #default="{ row }">{{ row.target_structure_id ?? '—' }}</template>
          </el-table-column>
          <el-table-column label="来源结构" width="100">
            <template #default="{ row }">{{ row.source_structure_id ?? '—' }}</template>
          </el-table-column>
          <el-table-column prop="note" label="备注" min-width="120" show-overflow-tooltip />
          <el-table-column v-if="canEditLines" label="操作" width="130" fixed="right">
            <template #default="{ row }">
              <el-button
                link
                type="primary"
                data-test="ec-line-edit"
                @click="openEditLine(row)"
              >
                编辑
              </el-button>
              <el-button
                link
                type="danger"
                data-test="ec-line-delete"
                @click="handleDeleteLine(row)"
              >
                删除
              </el-button>
            </template>
          </el-table-column>
          <template #empty>
            <span data-test="ec-lines-empty">暂无明细</span>
          </template>
        </el-table>
      </AppCard>

      <AppCard title="影响预览（只读）">
        <div class="ec-impact">
          <el-alert
            type="info"
            :closable="false"
            show-icon
            data-test="ec-impact-readonly"
            title="影响预览为只读信息，仅供评审参考；本页不会修改生产 BOM 或工单。"
          />
          <el-alert
            v-if="impactError"
            type="error"
            :closable="false"
            show-icon
            data-test="ec-impact-error"
            :title="impactError"
          />

          <div class="ec-impact__section">
            <h4 class="ec-impact__title">
              {{ impactSection(IMPACT_PARENT_KEY)?.label }}
              <span class="ec-impact__count">({{ impactRows(IMPACT_PARENT_KEY).length }})</span>
            </h4>
            <el-table
              v-loading="impactLoading"
              :data="impactRows(IMPACT_PARENT_KEY)"
              :row-key="IMPACT_ROW_KEYS[IMPACT_PARENT_KEY]"
              border
              size="small"
              data-test="ec-impact-parent-table"
            >
              <el-table-column
                v-for="field in impactFields(IMPACT_PARENT_KEY)"
                :key="field"
                :label="impactLabel(IMPACT_PARENT_KEY, field)"
                v-bind="IMPACT_COLUMN_SIZES[field] || {}"
              >
                <template #default="{ row }">{{ impactCell(field, row) }}</template>
              </el-table-column>
              <template #empty>
                <span data-test="ec-impact-parent-empty">无受影响父项结构</span>
              </template>
            </el-table>
          </div>

          <div class="ec-impact__section">
            <h4 class="ec-impact__title">
              {{ impactSection(IMPACT_WORK_ORDER_KEY)?.label }}
              <span class="ec-impact__count">({{ impactRows(IMPACT_WORK_ORDER_KEY).length }})</span>
            </h4>
            <el-table
              v-loading="impactLoading"
              :data="impactRows(IMPACT_WORK_ORDER_KEY)"
              :row-key="IMPACT_ROW_KEYS[IMPACT_WORK_ORDER_KEY]"
              border
              size="small"
              data-test="ec-impact-work-order-table"
            >
              <el-table-column
                v-for="field in impactFields(IMPACT_WORK_ORDER_KEY)"
                :key="field"
                :label="impactLabel(IMPACT_WORK_ORDER_KEY, field)"
                v-bind="IMPACT_COLUMN_SIZES[field] || {}"
              >
                <template #default="{ row }">{{ impactCell(field, row) }}</template>
              </el-table-column>
              <template #empty>
                <span data-test="ec-impact-work-order-empty">无在途工单</span>
              </template>
            </el-table>
          </div>

          <div
            v-for="section in extraImpactSections"
            :key="section.key"
            class="ec-impact__section"
            :data-test="`ec-impact-extra-${section.key}`"
          >
            <h4 class="ec-impact__title">
              {{ section.label }}
              <span class="ec-impact__count">({{ section.count }})</span>
              <el-tag v-if="section.truncated" size="small" type="warning">
                已截断
              </el-tag>
            </h4>
            <el-table
              :data="section.items"
              border
              size="small"
              :data-test="`ec-impact-${section.key}-table`"
            >
              <el-table-column
                v-for="col in impactColumns(section)"
                :key="col.prop"
                :prop="col.prop"
                :label="col.label"
                min-width="110"
              />
              <template #empty>
                <span>暂无数据</span>
              </template>
            </el-table>
          </div>
        </div>
      </AppCard>

      <el-dialog
        v-model="lineDialogVisible"
        :title="lineDialogMode === 'add' ? '新增变更明细' : '编辑变更明细'"
        width="620px"
        data-test="ec-line-dialog"
        @closed="resetLineForm"
      >
        <el-form :model="lineForm" label-width="150px">
          <el-form-item label="变更动作">
            <el-select v-model="lineForm.line_type" data-test="ec-line-form-type">
              <el-option
                v-for="item in lineTypeOptions"
                :key="item.value"
                :label="item.label"
                :value="item.value"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="组件物料 ID">
            <el-input-number
              v-model="lineForm.component_item_id"
              :controls="false"
              :min="1"
              data-test="ec-line-form-component"
            />
          </el-form-item>
          <el-form-item label="目标结构 ID">
            <el-input-number
              v-model="lineForm.target_structure_id"
              :controls="false"
              :min="1"
              :disabled="Boolean(lines.length)"
              data-test="ec-line-form-target-structure"
            />
            <span class="ec-line-form__hint">同一变更单内必须一致，已有明细时不可改</span>
          </el-form-item>
          <el-form-item v-if="lineForm.line_type !== 'remove'" label="来源工程结构 ID">
            <el-input-number
              v-model="lineForm.source_structure_id"
              :controls="false"
              :min="1"
              data-test="ec-line-form-source-structure"
            />
          </el-form-item>
          <el-form-item v-if="lineForm.line_type !== 'remove'" label="来源结构行 ID">
            <el-input-number
              v-model="lineForm.source_structure_line_id"
              :controls="false"
              :min="1"
              data-test="ec-line-form-source-line"
            />
          </el-form-item>
          <el-form-item v-if="lineForm.line_type !== 'add'" label="目标结构行 ID">
            <el-input-number
              v-model="lineForm.structure_line_id"
              :controls="false"
              :min="1"
              data-test="ec-line-form-target-line"
            />
          </el-form-item>
          <el-form-item v-if="lineForm.line_type !== 'remove'" label="新单位用量">
            <el-input-number
              v-model="lineForm.new_qty_per"
              :controls="false"
              :min="0"
              :precision="4"
              data-test="ec-line-form-qty"
            />
            <span class="ec-line-form__hint">与固定用量恰填一个</span>
          </el-form-item>
          <el-form-item v-if="lineForm.line_type !== 'remove'" label="新固定用量">
            <el-input-number
              v-model="lineForm.new_fixed_qty"
              :controls="false"
              :min="0"
              :precision="4"
              data-test="ec-line-form-fixed-qty"
            />
          </el-form-item>
          <el-form-item v-if="lineForm.line_type !== 'remove'" label="新失效日">
            <el-date-picker
              v-model="lineForm.new_valid_to"
              type="date"
              value-format="YYYY-MM-DD"
              placeholder="留空表示长期有效"
              data-test="ec-line-form-valid-to"
            />
          </el-form-item>
          <el-form-item v-if="lineForm.line_type !== 'remove'" label="可选件">
            <el-select
              v-model="lineForm.new_optional_flag"
              clearable
              placeholder="跟随来源行"
              data-test="ec-line-form-optional"
            >
              <el-option label="是" :value="true" />
              <el-option label="否" :value="false" />
            </el-select>
          </el-form-item>
          <el-form-item label="工序号">
            <el-input-number
              v-model="lineForm.operation_seq"
              :controls="false"
              data-test="ec-line-form-operation-seq"
            />
          </el-form-item>
          <el-form-item label="替代组编码">
            <el-input v-model="lineForm.substitute_group_code" data-test="ec-line-form-sub-group" />
          </el-form-item>
          <el-form-item label="备注">
            <el-input v-model="lineForm.note" type="textarea" :rows="2" />
          </el-form-item>
        </el-form>
        <template #footer>
          <el-button @click="lineDialogVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="lineFormSubmitting"
            data-test="ec-line-form-submit"
            @click="submitLineForm"
          >
            保存
          </el-button>
        </template>
      </el-dialog>
    </div>
  </PageShell>
</template>

<script setup>
import { computed, ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import { PageShell, AppCard, AppButton } from '@/components/common'
import { useAuthStore } from '@/stores/authStore'
import { can } from '@/services/domain/P02/permissionService'
import { getEnum } from '@/services/meta/metaEnumService'
import { useEnumOptions } from '@/composables/useEnumOptions'
import { metaService } from '@/services/meta/metaService'
import {
  getChange,
  getImpact,
  addLine,
  updateLine,
  deleteLine,
  submitChange,
  approveChange,
  rejectChange,
  cancelChange,
  applyChange,
  setAutoApply
} from '@/services/domain/D06/engineeringChangeService'

defineOptions({ name: 'EngineeringChangeDetailPage' })

// [B2-3 2026-11-13] 状态枚举由后端 /api/v2/meta/enums/engineering_change_status 下发，
// 前端不再维护 label/color 副本。
const statusLabelMap = ref({})
const statusTagMap = ref({})

// [UI-Downshift 批次二] 变更类型/差异行类型文案与色调由后端 /meta/enums/batch 下发
const { labelOf: enumLabelOf, toneOf: enumToneOf } = useEnumOptions([
  'engineering_change_type',
  'diff_line_type'
])

const route = useRoute()
const authStore = useAuthStore()

const change = ref(null)
const loading = ref(false)
const loadError = ref('')
const impact = ref(null)
const impactLoading = ref(false)
const impactError = ref('')
const acting = ref('')
const actionMessage = ref('')

const lineDialogVisible = ref(false)
const lineDialogMode = ref('add')
const lineFormSubmitting = ref(false)
const editingLineId = ref(null)
const lineForm = ref(defaultLineForm())

const lineTypeOptions = [
  { value: 'add', label: '新增' },
  { value: 'modify', label: '修改' },
  { value: 'remove', label: '移除' }
]

const changeId = computed(() => String(route.params.id ?? '').trim())
const pageTitle = computed(() => change.value?.change_no || '工程变更详情')
const lines = computed(() => change.value?.lines || [])
const parentStructures = computed(() => impact.value?.parent_structures || [])
const workOrders = computed(() => impact.value?.work_orders || [])

// [13.9 2026-12-13] 头部 14 项字段与两个只读影响分区的列集全部来自
// ui-meta detail.sections（engineering_change.yaml → ui_view_config.detail）。
// 页面只保留「值渲染 / 列宽 / 行键 / data-test」这类展示细节，不再抄一份字段清单。
const DETAIL_SECTIONS = ref([])
const HEADER_SECTION_KEY = 'engineering_change_header'
const IMPACT_PARENT_KEY = 'engineering_change_impact_parents'
const IMPACT_WORK_ORDER_KEY = 'engineering_change_impact_work_orders'

// 只读分区 fetcher 注册表：键与 yaml detail.facets[].customFetcher 对齐
const IMPACT_FETCHERS = {
  [IMPACT_PARENT_KEY]: () => parentStructures.value,
  [IMPACT_WORK_ORDER_KEY]: () => workOrders.value
}
const IMPACT_ROW_KEYS = {
  [IMPACT_PARENT_KEY]: 'structure_line_id',
  [IMPACT_WORK_ORDER_KEY]: 'work_order_id'
}
// 列宽属展示细节，按字段 id 保留；未声明的字段走自适应宽度
const IMPACT_COLUMN_SIZES = {
  structure_id: { width: 100 },
  item_id: { width: 100 },
  usage: { width: 100 },
  revision: { width: 100 },
  status: { width: 100 },
  structure_line_id: { width: 90 },
  component_item_id: { width: 100 },
  qty_per: { width: 100 },
  work_order_id: { width: 100 },
  work_order_no: { 'min-width': 150 },
  components: { 'min-width': 200 },
  created_at: { width: 170 }
}

function detailSection(key) {
  return DETAIL_SECTIONS.value.find(
    (section) => section.key === key || section.customFetcher === key
  ) || null
}

const headerSection = computed(() => detailSection(HEADER_SECTION_KEY))
const headerFields = computed(() => headerSection.value?.fields || [])

function headerLabel(field) {
  return headerSection.value?.field_labels?.[field] || field
}

function headerSpan(field) {
  return headerSection.value?.col_span_map?.[field] || 1
}

function headerValue(field) {
  return change.value?.[field] ?? '—'
}

function impactSection(key) {
  return detailSection(key)
}

function impactFields(key) {
  return impactSection(key)?.fields || []
}

function impactLabel(key, field) {
  return impactSection(key)?.field_labels?.[field] || field
}

function impactRows(key) {
  const fetcher = IMPACT_FETCHERS[key]
  return fetcher ? fetcher() : []
}

function impactCell(field, row) {
  if (field === 'components') return componentsLabel(row)
  if (field === 'qty_per') return fmt(row.qty_per)
  return row[field] ?? '—'
}

async function loadDetailMeta() {
  try {
    const meta = await metaService.getUiMeta('engineering_change')
    DETAIL_SECTIONS.value = meta?.detail?.sections || []
  } catch {
    // ui-meta 不可用时不阻塞单据加载；详情声明缺失即按空分区渲染
    DETAIL_SECTIONS.value = []
  }
}

// P2-2：段名 / 顺序 / 中文标签全部来自后端 impacts 注册表；前端只负责列展示。
const IMPACT_COLUMNS = {
  purchase_order_lines: [
    { prop: 'order_no', label: '采购订单' },
    { prop: 'line_no', label: '行号' },
    { prop: 'item_id', label: '物料 ID' },
    { prop: 'qty', label: '数量' },
    { prop: 'requested_date', label: '需求日期' },
    { prop: 'status', label: '状态' }
  ],
  work_definition_requirements: [
    { prop: 'code', label: '作业定义' },
    { prop: 'item_id', label: '物料 ID' },
    { prop: 'operation_seq', label: '工序' },
    { prop: 'qty_per', label: '单位用量' }
  ],
  inventory_balances: [
    { prop: 'item_id', label: '物料 ID' },
    { prop: 'qty_on_hand', label: '在手数量' },
    { prop: 'qty_reserved', label: '预留数量' }
  ]
}
const extraImpactSections = computed(() =>
  Object.values(impact.value?.impacts || {})
    .filter((section) => !['parent_structures', 'work_orders'].includes(section.key))
    .sort((a, b) => (a.order || 0) - (b.order || 0))
)

function impactColumns(section) {
  const columns = IMPACT_COLUMNS[section.key]
  if (columns) return columns
  return Object.keys(section.items?.[0] || {}).map((prop) => ({ prop, label: prop }))
}

const breadcrumbs = computed(() => {
  const crumbs = [{ label: '工程变更', to: '/master-data/engineering-change' }]
  if (change.value?.change_no) crumbs.push({ label: change.value.change_no })
  return crumbs
})

const hasCreate = computed(
  () => can('engineering_change_create', { objectType: 'engineering_change', authStore })
)
const hasApprove = computed(
  () => can('engineering_change_approve', { objectType: 'engineering_change', authStore })
)
const hasApply = computed(
  () => can('engineering_change_apply', { objectType: 'engineering_change', authStore })
)
const status = computed(() => change.value?.status)

const canSubmit = computed(() => status.value === 'draft' && hasCreate.value)
const canApprove = computed(() => status.value === 'in_review' && hasApprove.value)
const canReject = computed(() => status.value === 'in_review' && hasApprove.value)
const canCancel = computed(
  () => ['draft', 'in_review', 'approved'].includes(status.value) && hasCreate.value
)
const canApply = computed(() => status.value === 'approved' && hasApply.value)
// P2-1：draft / in_review / approved 可 opt-in/out；applied / rejected / cancelled 只读。
const canToggleAutoApply = computed(
  () => ['draft', 'in_review', 'approved'].includes(status.value) && hasApply.value
)
const autoApplyOn = computed(
  () => change.value?.is_auto_apply === true || change.value?.is_auto_apply === 1
)
// AC-G4-19：仅 draft / in_review 可增删改明细；in_review 修改后后端自动回 draft。
const canEditLines = computed(
  () => ['draft', 'in_review'].includes(status.value) && hasCreate.value
)

function statusLabel(value) {
  return statusLabelMap.value[value] || value || '—'
}

function statusTagType(value) {
  return statusTagMap.value[value] || 'info'
}

function changeTypeLabel(value) {
  return enumLabelOf('engineering_change_type', value) || value || '—'
}

function lineTypeLabel(value) {
  return enumLabelOf('diff_line_type', value) || value || '—'
}

function lineTypeTagType(value) {
  return enumToneOf('diff_line_type', value, 'info')
}

function fmt(value) {
  return value === null || value === undefined || value === '' ? '—' : value
}

function optionalLabel(value) {
  if (value === true || value === 1) return '是'
  if (value === false || value === 0) return '否'
  return '—'
}

function defaultLineForm() {
  return {
    line_type: 'add',
    component_item_id: null,
    target_structure_id: null,
    source_structure_id: null,
    source_structure_line_id: null,
    structure_line_id: null,
    new_qty_per: null,
    new_fixed_qty: null,
    new_valid_to: '',
    new_optional_flag: null,
    operation_seq: null,
    substitute_group_code: '',
    note: ''
  }
}

function resetLineForm() {
  lineForm.value = defaultLineForm()
  editingLineId.value = null
  lineDialogMode.value = 'add'
}

function openAddLine() {
  resetLineForm()
  lineForm.value.target_structure_id =
    change.value?.target_structure_id
    ?? lines.value[0]?.target_structure_id
    ?? null
  lineDialogVisible.value = true
}

function openEditLine(row) {
  lineDialogMode.value = 'edit'
  editingLineId.value = row.id
  lineForm.value = {
    line_type: row.line_type || 'add',
    component_item_id: row.component_item_id ?? null,
    target_structure_id: row.target_structure_id ?? null,
    source_structure_id: row.source_structure_id ?? null,
    source_structure_line_id: row.source_structure_line_id ?? null,
    structure_line_id: row.structure_line_id ?? null,
    new_qty_per: row.new_qty_per ?? null,
    new_fixed_qty: row.new_fixed_qty ?? null,
    new_valid_to: row.new_valid_to || '',
    new_optional_flag: row.new_optional_flag ?? null,
    operation_seq: row.operation_seq ?? null,
    substitute_group_code: row.substitute_group_code || '',
    note: row.note || ''
  }
  lineDialogVisible.value = true
}

function buildLinePayload() {
  const form = lineForm.value
  const payload = {
    line_type: form.line_type,
    component_item_id: form.component_item_id
  }
  if (form.target_structure_id != null) {
    payload.target_structure_id = form.target_structure_id
  }
  if (form.line_type !== 'add' && form.structure_line_id != null) {
    payload.structure_line_id = form.structure_line_id
  }
  if (form.line_type !== 'remove') {
    if (form.source_structure_id != null) {
      payload.source_structure_id = form.source_structure_id
    }
    if (form.source_structure_line_id != null) {
      payload.source_structure_line_id = form.source_structure_line_id
    }
    if (form.new_qty_per !== null && form.new_qty_per !== '') {
      payload.new_qty_per = form.new_qty_per
    }
    if (form.new_fixed_qty !== null && form.new_fixed_qty !== '') {
      payload.new_fixed_qty = form.new_fixed_qty
    }
    if (form.new_valid_to) payload.new_valid_to = form.new_valid_to
    if (form.new_optional_flag !== null) {
      payload.new_optional_flag = form.new_optional_flag
    }
  }
  if (form.operation_seq !== null && form.operation_seq !== '') {
    payload.operation_seq = form.operation_seq
  }
  if (form.substitute_group_code) {
    payload.substitute_group_code = form.substitute_group_code
  }
  if (form.note) payload.note = form.note
  return payload
}

async function submitLineForm() {
  const form = lineForm.value
  if (!form.line_type) {
    loadError.value = '请选择变更动作'
    return
  }
  if (form.component_item_id == null) {
    loadError.value = '请填写组件物料 ID'
    return
  }
  if (lineDialogMode.value === 'add' && !lines.value.length
    && form.target_structure_id == null) {
    loadError.value = '请填写目标结构 ID'
    return
  }
  lineFormSubmitting.value = true
  loadError.value = ''
  actionMessage.value = ''
  try {
    const payload = buildLinePayload()
    const result = lineDialogMode.value === 'add'
      ? await addLine(changeId.value, payload)
      : await updateLine(changeId.value, editingLineId.value, payload)
    if (!result.success) {
      loadError.value = errorMessage(result, '明细保存失败')
      return
    }
    actionMessage.value = lineDialogMode.value === 'add' ? '已新增明细' : '已更新明细'
    lineDialogVisible.value = false
    await reload()
  } catch (e) {
    loadError.value = e?.message || '明细保存失败'
  } finally {
    lineFormSubmitting.value = false
  }
}

async function handleDeleteLine(row) {
  try {
    await ElMessageBox.confirm(`确认删除第 ${row.line_no} 行明细吗？`, '删除明细', {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      type: 'warning'
    })
  } catch (e) {
    return
  }
  runAction(
    'delete-line',
    () => deleteLine(changeId.value, row.id),
    `已删除第 ${row.line_no} 行明细`
  )
}

function componentsLabel(row) {
  const components = Array.isArray(row?.components) ? row.components : []
  if (components.length === 0) return '—'
  return components
    .map(item => `物料 ${item.component_item_id ?? '—'} × ${fmt(item.qty_required)}`)
    .join('；')
}

function errorMessage(result, fallback) {
  return result?.message || fallback
}

async function handleToggleAutoApply(value) {
  const target = change.value
  if (!target) return
  const previous = target.is_auto_apply
  target.is_auto_apply = value ? 1 : 0
  acting.value = 'auto-apply'
  loadError.value = ''
  actionMessage.value = ''
  try {
    const result = await setAutoApply(changeId.value, value === true)
    if (!result.success) {
      target.is_auto_apply = previous
      loadError.value = errorMessage(result, '自动应用设置失败')
      return
    }
    actionMessage.value = value ? '已开启到期自动应用' : '已关闭到期自动应用'
    await loadChange()
  } catch (e) {
    target.is_auto_apply = previous
    loadError.value = e?.message || '自动应用设置失败'
  } finally {
    acting.value = ''
  }
}

async function loadChange() {
  if (!changeId.value) {
    loadError.value = '缺少变更单 ID'
    return
  }
  loading.value = true
  loadError.value = ''
  try {
    const result = await getChange(changeId.value)
    if (!result.success) {
      loadError.value = errorMessage(result, '工程变更单详情查询失败')
      return
    }
    change.value = result.data || null
  } catch (e) {
    loadError.value = e?.message || '工程变更单详情查询失败'
  } finally {
    loading.value = false
  }
}

async function loadImpact() {
  if (!changeId.value) return
  impactLoading.value = true
  impactError.value = ''
  try {
    const result = await getImpact(changeId.value)
    if (!result.success) {
      impactError.value = errorMessage(result, '影响预览查询失败')
      return
    }
    impact.value = result.data || null
  } catch (e) {
    impactError.value = e?.message || '影响预览查询失败'
  } finally {
    impactLoading.value = false
  }
}

async function reload() {
  await Promise.all([loadChange(), loadImpact()])
}

async function runAction(action, fn, successText) {
  acting.value = action
  actionMessage.value = ''
  try {
    const result = await fn()
    if (!result.success) {
      loadError.value = errorMessage(result, '操作失败')
      return
    }
    actionMessage.value = successText
    await reload()
  } catch (e) {
    if (e !== 'cancel' && e !== 'close') {
      loadError.value = e?.message || '操作失败'
    }
  } finally {
    acting.value = ''
  }
}

async function handleSubmit() {
  try {
    await ElMessageBox.confirm(
      '提交后仍可修改明细，修改会自动退回草稿；确定提交评审吗？',
      '提交评审',
      {
        confirmButtonText: '确定',
        cancelButtonText: '取消',
        type: 'warning'
      }
    )
  } catch (e) {
    return
  }
  runAction('submit', () => submitChange(changeId.value), '已提交评审')
}

async function handleApprove() {
  try {
    await ElMessageBox.confirm('确认批准该工程变更单吗？', '批准', {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      type: 'warning'
    })
  } catch (e) {
    return
  }
  runAction('approve', () => approveChange(changeId.value), '已批准')
}

async function handleReject() {
  let reason = ''
  try {
    const prompt = await ElMessageBox.prompt('请填写驳回原因（必填）', '驳回', {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      inputValidator: value => (value && value.trim() ? true : '驳回原因不能为空')
    })
    reason = (prompt.value || '').trim()
  } catch (e) {
    return
  }
  runAction('reject', () => rejectChange(changeId.value, reason), '已驳回')
}

async function handleCancel() {
  try {
    await ElMessageBox.confirm('确认取消该工程变更单吗？', '取消', {
      confirmButtonText: '确定',
      cancelButtonText: '返回',
      type: 'warning'
    })
  } catch (e) {
    return
  }
  runAction('cancel', () => cancelChange(changeId.value), '已取消')
}

async function handleApply() {
  try {
    await ElMessageBox.confirm(
      '应用后将按生效日切换生产 BOM 结构行，且不可自动回滚，确定继续吗？',
      '应用到生产 BOM',
      { confirmButtonText: '确定应用', cancelButtonText: '取消', type: 'warning' }
    )
  } catch (e) {
    return
  }
  runAction('apply', () => applyChange(changeId.value), '已应用到生产 BOM')
}

async function loadStatusEnum() {
  try {
    const items = await getEnum('engineering_change_status')
    statusLabelMap.value = Object.fromEntries(items.map(item => [item.value, item.label]))
    statusTagMap.value = Object.fromEntries(
      items.filter(item => item.color).map(item => [item.value, item.color])
    )
  } catch (e) {
    statusLabelMap.value = {}
    statusTagMap.value = {}
  }
}

onMounted(() => {
  loadStatusEnum()
  loadDetailMeta()
  loadChange()
  loadImpact()
})
</script>

<style scoped lang="scss">
.ec-detail {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md);
}

.ec-impact {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md);
}

.ec-impact__section {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-xs);
}

.ec-impact__title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.ec-impact__count {
  font-weight: 400;
  color: var(--color-text-tertiary);
}

.ec-auto-apply-hint {
  margin-left: var(--spacing-xs);
  font-size: 12px;
  color: var(--color-text-tertiary);
}
</style>
