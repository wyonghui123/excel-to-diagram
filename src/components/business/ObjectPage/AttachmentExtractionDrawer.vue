<template>
  <el-drawer
    v-model="visible"
    title="发票识别结果"
    size="62%"
    destroy-on-close
    @open="handleOpen"
    @closed="handleClosed"
  >
    <div v-loading="loading" class="ae-root">
      <el-empty v-if="!extraction" description="该附件尚未识别">
        <el-button
          v-if="!readonly"
          type="primary"
          :loading="enqueuing"
          @click="handleEnqueue()"
        >开始识别</el-button>
      </el-empty>

      <template v-else>
        <div class="ae-status">
          <el-tag :type="statusMeta.type" size="small">{{ statusMeta.label }}</el-tag>
          <span class="ae-status__meta">
            通道 {{ extraction.channel || '—' }}
            · 置信度 {{ confidenceText }}
          </span>
          <el-button
            v-if="canCancel && !readonly"
            size="small"
            :loading="cancelling"
            @click="handleCancel"
          >取消</el-button>
        </div>

        <el-alert
          v-if="isFailed"
          type="error"
          :closable="false"
          class="ae-alert"
        >
          <template #title>识别失败：{{ errorLabel(extraction.error_code) }}</template>
          <div v-if="extraction.error_message" class="ae-alert__text">{{ extraction.error_message }}</div>
          <el-button
            v-if="!readonly"
            size="small"
            type="primary"
            class="ae-alert__action"
            :loading="enqueuing"
            @click="handleEnqueue(true)"
          >重试</el-button>
        </el-alert>

        <template v-if="isSucceeded">
          <div class="ae-tags">
            <el-tag size="small" effect="plain">处置：{{ dispositionLabel }}</el-tag>
            <el-tag v-if="extraction.disposition_reason" size="small" type="warning" effect="plain">
              {{ extraction.disposition_reason }}
            </el-tag>
            <el-tag v-if="extraction.doc_subtype" size="small" effect="plain">
              票种：{{ extraction.doc_subtype }}
            </el-tag>
            <el-tag v-if="extraction.verify_status" size="small" effect="plain">
              查验：{{ verifyLabel(extraction.verify_status) }}
            </el-tag>
            <el-link
              v-if="extraction.draft_target_id"
              type="primary"
              :underline="false"
            >已建草稿 #{{ extraction.draft_target_id }}</el-link>
          </div>

          <el-alert
            v-if="precheck && !precheck.ok"
            type="error"
            :closable="false"
            class="ae-alert"
          >
            <template #title>建草稿预检未通过：{{ precheck.code }}</template>
            <div class="ae-alert__text">{{ precheck.message }}</div>
          </el-alert>

          <el-alert
            v-if="warnings.length"
            type="warning"
            :closable="false"
            class="ae-alert"
          >
            <template #title>需关注</template>
            <ul class="ae-warnings">
              <li v-for="w in warnings" :key="w">{{ warningLabel(w) }}</li>
            </ul>
          </el-alert>

          <div v-if="previewUrl" class="ae-preview">
            <div class="ae-preview__stage">
              <img :src="previewUrl" class="ae-preview__image" alt="附件预览">
              <span
                v-for="box in boxes"
                :key="box.id"
                class="ae-preview__box"
                :class="{ 'ae-preview__box--active': hoveredFieldId === box.id }"
                :style="box.style"
                :title="box.label"
              />
            </div>
            <p class="ae-preview__hint">框选高亮为识别定位；悬停字段行可定位</p>
          </div>

          <h4 class="ae-title">头字段</h4>
          <el-table
            :data="headerFields"
            size="small"
            border
            empty-text="无头字段"
            @cell-mouse-enter="(row) => (hoveredFieldId = row.id)"
            @cell-mouse-leave="hoveredFieldId = null"
          >
            <el-table-column label="字段" width="170">
              <template #default="{ row }">{{ fieldLabel(row.field_key) }}</template>
            </el-table-column>
            <el-table-column label="值" min-width="200">
              <template #default="{ row }">
                <el-input
                  v-if="!readonly"
                  v-model="row.editValue"
                  size="small"
                  @change="handlePatch(row)"
                  @keyup.enter="handlePatch(row)"
                />
                <span v-else>{{ row.field_value || '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="置信度" width="90">
              <template #default="{ row }">
                <el-tag :type="confidenceType(row.confidence)" size="small">
                  {{ formatConfidence(row.confidence) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="来源" width="80">
              <template #default="{ row }">{{ row.is_inferred ? '推断' : '直读' }}</template>
            </el-table-column>
            <el-table-column label="状态" width="80">
              <template #default="{ row }">
                <el-tag v-if="row.is_ambiguous" type="warning" size="small">歧义</el-tag>
                <span v-else>—</span>
              </template>
            </el-table-column>
          </el-table>

          <template v-for="group in lineGroups" :key="group.lineNo">
            <h4 class="ae-title">明细行 {{ group.lineNo }}</h4>
            <el-table :data="group.fields" size="small" border>
              <el-table-column label="字段" width="170">
                <template #default="{ row }">{{ fieldLabel(row.field_key) }}</template>
              </el-table-column>
              <el-table-column label="值" min-width="200">
                <template #default="{ row }">
                  <el-input
                    v-if="!readonly"
                    v-model="row.editValue"
                    size="small"
                    @change="handlePatch(row)"
                    @keyup.enter="handlePatch(row)"
                  />
                  <span v-else>{{ row.field_value || '—' }}</span>
                </template>
              </el-table-column>
              <el-table-column label="置信度" width="90">
                <template #default="{ row }">
                  <el-tag :type="confidenceType(row.confidence)" size="small">
                    {{ formatConfidence(row.confidence) }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="状态" width="80">
                <template #default="{ row }">
                  <el-tag v-if="row.is_ambiguous" type="warning" size="small">歧义</el-tag>
                  <span v-else>—</span>
                </template>
              </el-table-column>
            </el-table>
          </template>

          <div v-if="!readonly" class="ae-actions">
            <el-select v-model="verifyStatus" size="small" style="width: 150px">
              <el-option label="查验一致" value="verified" />
              <el-option label="查验不一致" value="mismatch" />
              <el-option label="发票作废" value="voided" />
              <el-option label="查验异常" value="error" />
            </el-select>
            <el-button size="small" :loading="verifying" @click="handleVerify">登记查验</el-button>
            <el-button
              type="primary"
              size="small"
              :disabled="!precheck || !precheck.ok"
              :loading="drafting"
              @click="handleCreateDraft"
            >建采购发票草稿</el-button>
          </div>
        </template>
      </template>
    </div>
  </el-drawer>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useMessage } from '@/composables/useMessage'
import { fetchAttachmentBlob } from '@/services/meta/attachmentService'
import {
  cancelExtraction,
  createDraft,
  enqueueExtraction,
  getExtraction,
  listExtractionFields,
  listExtractions,
  patchExtractionField,
  recordVerification,
} from '@/services/domain/P05/extractionService'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  attachment: { type: Object, default: null },
  objectType: { type: String, default: null },
  objectId: { type: [String, Number], default: null },
  readonly: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'draft-created'])

const message = useMessage()

const visible = computed({
  get: () => props.modelValue,
  set: (value) => emit('update:modelValue', value),
})

const FIELD_LABELS = {
  supplier_invoice_no: '发票号码',
  invoice_code: '发票代码',
  check_code: '校验码',
  invoice_date: '开票日期',
  invoice_type: '发票类型',
  supplier_name: '销售方名称',
  supplier_tax_no: '销售方税号',
  buyer_name: '购买方名称',
  buyer_tax_no: '购买方税号',
  currency: '币种',
  net_amount: '不含税金额',
  tax_amount: '税额',
  gross_amount: '价税合计',
  drawer: '开票人',
  invoice_subtype: '票种子类',
  original_invoice_no: '原发票号码',
  red_confirmation_no: '红字确认单号',
  remarks: '备注',
  item_name: '货物名称',
  item_tax_no: '货物税号',
  qty: '数量',
  uom: '单位',
  unit_price: '单价',
  tax_rate: '税率(%)',
  line_net_amount: '行不含税金额',
  line_tax_amount: '行税额',
  line_gross_amount: '行价税合计',
}

const STATUS_META = {
  queued: { label: '排队中', type: 'info' },
  running: { label: '识别中', type: 'warning' },
  succeeded: { label: '识别成功', type: 'success' },
  failed: { label: '识别失败', type: 'danger' },
  cancelled: { label: '已取消', type: 'info' },
  skipped: { label: '已跳过', type: 'info' },
}

const ERROR_LABELS = {
  extraction_timeout: '识别超时',
  extraction_engine_crash: '识别引擎异常',
  extraction_bad_xml: 'XML 文件损坏',
  extraction_unreadable: '文件无法读取',
  extraction_no_text: '未识别到有效文本',
  extraction_page_limit: '页数超过上限',
  extraction_pdf_page_limit: 'PDF 页数超过上限',
}

const WARNING_LABELS = {
  lines_total_mismatch: '明细合计与票面金额不一致',
  invoice_no_suspect: '发票号码位数异常',
  invoice_date_future: '开票日期晚于今天',
  buyer_mismatch: '购买方税号与我方组织不完全匹配',
  duplicate_invoice_suspected: '疑似重复发票',
  type_low_confidence: '票种推断置信度偏低',
  invoice_already_used: '该发票已用于其他抽取记录',
}

const VERIFY_LABELS = {
  unverified: '未查验',
  verified: '已验证',
  mismatch: '不一致',
  voided: '已作废',
  error: '查验异常',
}

const DISPOSITION_LABELS = {
  pending: '待定',
  ap_draft: '可建应付草稿',
  expense: '费用报销',
  excluded: '不纳入',
  unsupported: '不支持',
}

const loading = ref(false)
const enqueuing = ref(false)
const cancelling = ref(false)
const verifying = ref(false)
const drafting = ref(false)
const extraction = ref(null)
const precheck = ref(null)
const fields = ref([])
const verifyStatus = ref('verified')
const hoveredFieldId = ref(null)
const previewUrl = ref('')
let pollTimer = null

const statusMeta = computed(() => STATUS_META[extraction.value?.status] || {
  label: extraction.value?.status || '未知', type: 'info',
})
const isFailed = computed(() => extraction.value?.status === 'failed')
const isSucceeded = computed(() => extraction.value?.status === 'succeeded')
const canCancel = computed(() => ['queued', 'running'].includes(extraction.value?.status))
const confidenceText = computed(() => formatConfidence(extraction.value?.confidence_avg))
const warnings = computed(() => precheck.value?.details?.warnings || [])
const dispositionLabel = computed(
  () => DISPOSITION_LABELS[extraction.value?.disposition] || extraction.value?.disposition || '—',
)

const headerFields = computed(() => fields.value.filter((f) => f.line_no === 0))
const lineGroups = computed(() => {
  const groups = new Map()
  for (const field of fields.value) {
    if (!field.line_no) continue
    if (!groups.has(field.line_no)) groups.set(field.line_no, [])
    groups.get(field.line_no).push(field)
  }
  return Array.from(groups.entries())
    .sort((a, b) => a[0] - b[0])
    .map(([lineNo, list]) => ({ lineNo, fields: list }))
})

const boxes = computed(() => {
  if (!previewUrl.value) return []
  return fields.value
    .filter((f) => hasNormalizedBox(f))
    .map((f) => ({
      id: f.id,
      label: fieldLabel(f.field_key),
      style: {
        left: `${Number(f.bbox_x) * 100}%`,
        top: `${Number(f.bbox_y) * 100}%`,
        width: `${Number(f.bbox_w) * 100}%`,
        height: `${Number(f.bbox_h) * 100}%`,
      },
    }))
})

function hasNormalizedBox(field) {
  const values = [field.bbox_x, field.bbox_y, field.bbox_w, field.bbox_h].map(Number)
  if (values.some((v) => !Number.isFinite(v))) return false
  const [x, y, w, h] = values
  return x >= 0 && y >= 0 && w > 0 && h > 0 && x + w <= 1 && y + h <= 1
}

function fieldLabel(key) {
  return FIELD_LABELS[key] || key
}

function warningLabel(code) {
  return WARNING_LABELS[code] || code
}

function verifyLabel(value) {
  return VERIFY_LABELS[value] || value
}

function errorLabel(code) {
  return ERROR_LABELS[code] || code || '未知错误'
}

function formatConfidence(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return `${Math.round(n * 100)}%`
}

function confidenceType(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) return 'info'
  if (n >= 0.9) return 'success'
  if (n >= 0.7) return 'warning'
  return 'danger'
}

function friendlyError(res) {
  return res?.message || res?.code || '操作失败'
}

async function loadDetail() {
  if (!extraction.value?.id) return
  const res = await getExtraction(extraction.value.id)
  if (!res.success) {
    message.error(friendlyError(res))
    return
  }
  extraction.value = res.data?.extraction || null
  precheck.value = res.data?.precheck || null
  if (extraction.value) {
    verifyStatus.value = extraction.value.verify_status === 'unverified'
      ? 'verified'
      : (extraction.value.verify_status || 'verified')
  }
}

async function loadFields() {
  if (!extraction.value?.id) return
  const res = await listExtractionFields(extraction.value.id)
  if (!res.success) {
    message.error(friendlyError(res))
    return
  }
  const list = res.data?.items || []
  fields.value = list.map((f) => ({ ...f, editValue: f.field_value ?? '' }))
}

async function loadPreview() {
  releasePreview()
  const mime = props.attachment?.mime_type || ''
  if (!mime.startsWith('image/')) return
  try {
    const res = await fetchAttachmentBlob(props.attachment, {
      targetType: props.objectType,
      targetId: props.objectId,
      inline: true,
    })
    if (res.success && res.data) previewUrl.value = window.URL.createObjectURL(res.data)
  } catch {
    // 预览失败不影响字段展示
    previewUrl.value = ''
  }
}

function releasePreview() {
  if (previewUrl.value) window.URL.revokeObjectURL(previewUrl.value)
  previewUrl.value = ''
}

async function loadLatest() {
  const attachmentId = props.attachment?.id
  if (!attachmentId) {
    extraction.value = null
    return
  }
  loading.value = true
  try {
    const res = await listExtractions(attachmentId)
    if (!res.success) {
      message.error(friendlyError(res))
      extraction.value = null
      return
    }
    const list = res.data?.items || []
    extraction.value = list[0] || null
    if (extraction.value) {
      await loadDetail()
      await loadFields()
      await loadPreview()
    }
    schedulePolling()
  } finally {
    loading.value = false
  }
}

function schedulePolling() {
  stopPolling()
  if (!canCancel.value) return
  pollTimer = window.setInterval(async () => {
    await loadDetail()
    if (!canCancel.value) stopPolling()
  }, 3000)
}

function stopPolling() {
  if (pollTimer) window.clearInterval(pollTimer)
  pollTimer = null
}

async function handleOpen() {
  await loadLatest()
}

function handleClosed() {
  stopPolling()
  releasePreview()
  extraction.value = null
  precheck.value = null
  fields.value = []
  hoveredFieldId.value = null
}

async function handleEnqueue(force = false) {
  if (!props.attachment?.id) return
  enqueuing.value = true
  try {
    const res = await enqueueExtraction(props.attachment.id, { force })
    if (!res.success) {
      message.error(friendlyError(res))
      return
    }
    message.success(force ? '已重新提交识别' : '已提交识别')
    await loadLatest()
  } finally {
    enqueuing.value = false
  }
}

async function handleCancel() {
  if (!extraction.value?.id) return
  cancelling.value = true
  try {
    const res = await cancelExtraction(extraction.value.id)
    if (!res.success) {
      message.error(friendlyError(res))
      return
    }
    message.success('已取消')
    await loadLatest()
  } finally {
    cancelling.value = false
  }
}

async function handlePatch(row) {
  if (!extraction.value?.id) return
  if (String(row.editValue ?? '') === String(row.field_value ?? '')) return
  const res = await patchExtractionField(extraction.value.id, row.id, {
    fieldValue: row.editValue,
  })
  if (!res.success) {
    message.error(friendlyError(res))
    return
  }
  message.success('字段已修正')
  await loadDetail()
  await loadFields()
}

async function handleVerify() {
  if (!extraction.value?.id) return
  verifying.value = true
  try {
    const res = await recordVerification(extraction.value.id, {
      verifyStatus: verifyStatus.value,
    })
    if (!res.success) {
      message.error(friendlyError(res))
      return
    }
    message.success('查验结果已登记')
    await loadDetail()
  } finally {
    verifying.value = false
  }
}

async function handleCreateDraft() {
  if (!extraction.value?.id) return
  drafting.value = true
  try {
    const res = await createDraft(extraction.value.id)
    if (!res.success) {
      message.error(friendlyError(res))
      return
    }
    message.success(res.data?.created ? `已建草稿 ${res.data?.invoice_no || ''}` : '草稿已存在')
    await loadDetail()
    emit('draft-created', res.data)
  } finally {
    drafting.value = false
  }
}

watch(
  () => props.attachment?.id,
  () => {
    if (props.modelValue) loadLatest()
  },
)
</script>

<style scoped>
.ae-root {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 200px;
}

.ae-status {
  display: flex;
  align-items: center;
  gap: 10px;
}

.ae-status__meta {
  font-size: 12px;
  color: var(--el-text-color-secondary, #909399);
}

.ae-alert__text {
  font-size: 12px;
  margin-top: 2px;
}

.ae-alert__action {
  margin-top: 8px;
}

.ae-tags {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.ae-warnings {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
}

.ae-title {
  margin: 8px 0 0;
  font-size: 13px;
  font-weight: 600;
}

.ae-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding-top: 8px;
}

.ae-preview__stage {
  position: relative;
  display: inline-block;
  max-width: 100%;
}

.ae-preview__image {
  display: block;
  max-width: 100%;
  max-height: 360px;
}

.ae-preview__box {
  position: absolute;
  border: 1px solid var(--el-color-primary, #409eff);
  background: rgba(64, 158, 255, 0.12);
  pointer-events: none;
}

.ae-preview__box--active {
  border-width: 2px;
  background: rgba(64, 158, 255, 0.3);
}

.ae-preview__hint {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary, #909399);
}
</style>