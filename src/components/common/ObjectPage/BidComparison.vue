<template>
  <div v-loading="loading" class="bid-comparison">
    <div class="bc-statusbar">
      <div class="bc-statusbar__items">
        <div class="bc-meta">
          <span class="bc-meta__label">编号</span>
          <span class="bc-meta__value">{{ negotiationInfo.negotiation_no || '—' }}</span>
        </div>
        <div class="bc-meta">
          <span class="bc-meta__label">标题</span>
          <span class="bc-meta__value">{{ negotiationInfo.title || '—' }}</span>
        </div>
        <div class="bc-meta">
          <span class="bc-meta__label">状态</span>
          <el-tag size="small" :type="statusTagType">{{ statusLabel }}</el-tag>
        </div>
        <div class="bc-meta">
          <span class="bc-meta__label">截止</span>
          <span class="bc-meta__value">{{ formatDate(negotiationInfo.due_at) }}</span>
        </div>
        <div class="bc-meta">
          <span class="bc-meta__label">可见性</span>
          <span class="bc-meta__value">{{ visibilityLabel }}</span>
        </div>
        <div class="bc-meta">
          <span class="bc-meta__label">授标产出</span>
          <span class="bc-meta__value">{{ outcomeLabel }}</span>
        </div>
      </div>
      <div class="bc-statusbar__actions">
        <AppButton
          v-if="status === 'draft'"
          variant="primary"
          size="sm"
          :loading="actionLoading === 'publish'"
          :disabled="!!actionLoading"
          @click="handlePublish"
        >发布</AppButton>
        <AppButton
          v-if="status === 'published'"
          variant="secondary"
          size="sm"
          :loading="actionLoading === 'close'"
          :disabled="!!actionLoading"
          @click="handleClose"
        >关闭</AppButton>
        <AppButton
          v-if="status === 'closed'"
          variant="primary"
          size="sm"
          :loading="actionLoading === 'evaluation/start'"
          :disabled="!!actionLoading"
          @click="handleStartEvaluation"
        >开始评估</AppButton>
        <AppButton
          v-if="status === 'evaluating'"
          variant="primary"
          size="sm"
          :disabled="!!actionLoading"
          @click="awardVisible = true"
        >授标</AppButton>
        <AppButton
          v-if="canConvertToRfq"
          variant="secondary"
          size="sm"
          :loading="actionLoading === 'convert-to-rfq'"
          :disabled="!!actionLoading"
          @click="handleConvertToRfq"
        >转 RFQ</AppButton>
        <AppButton
          v-if="canCancel"
          variant="danger"
          size="sm"
          :loading="actionLoading === 'cancel'"
          :disabled="!!actionLoading"
          @click="handleCancel"
        >取消</AppButton>
      </div>
    </div>

    <el-empty
      v-if="sealed"
      description="密封报价将在截止后可见"
      :image-size="60"
    />

    <template v-else>
      <el-table
        :data="lines"
        size="small"
        border
        row-key="negotiation_line_id"
        class="bc-table"
      >
        <el-table-column type="expand" width="48" fixed="left">
          <template #default="{ row }">
            <div class="bc-offers">
              <el-table
                v-if="(row.offers || []).length"
                :data="row.offers"
                size="small"
                border
              >
                <el-table-column prop="supplier_name" label="供应商" min-width="160">
                  <template #default="{ row: offer }">{{ offer.supplier_name || '—' }}</template>
                </el-table-column>
                <el-table-column label="单价" width="120">
                  <template #default="{ row: offer }">
                    <span :class="{ 'bc-best': isBestOffer(row, offer) }">{{ formatPrice(offer.unit_price) }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="币种" width="80">
                  <template #default="{ row: offer }">{{ offer.currency || negotiationInfo.currency || '—' }}</template>
                </el-table-column>
                <el-table-column label="MOQ" width="90">
                  <template #default="{ row: offer }">{{ emptyText(offer.moq) }}</template>
                </el-table-column>
                <el-table-column label="交期(天)" width="100">
                  <template #default="{ row: offer }">{{ emptyText(offer.lead_time_days) }}</template>
                </el-table-column>
                <el-table-column label="有效期" width="130">
                  <template #default="{ row: offer }">{{ formatDate(offer.valid_to) }}</template>
                </el-table-column>
                <el-table-column label="已授标量" width="100">
                  <template #default="{ row: offer }">{{ emptyText(offer.awarded_qty, '0') }}</template>
                </el-table-column>
                <el-table-column label="授标状态" width="110">
                  <template #default="{ row: offer }">{{ offer.award_status || '—' }}</template>
                </el-table-column>
              </el-table>
              <div v-else class="bc-offers__empty">暂无报价</div>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="line_no" label="行号" width="80" fixed="left">
          <template #default="{ row }">{{ row.line_no }}</template>
        </el-table-column>
        <el-table-column label="描述" min-width="240">
          <template #default="{ row }">{{ row.description || '—' }}</template>
        </el-table-column>
        <el-table-column label="数量" width="100">
          <template #default="{ row }">{{ emptyText(row.qty) }}</template>
        </el-table-column>
        <el-table-column label="单位" width="80">
          <template #default="{ row }">{{ row.uom || '—' }}</template>
        </el-table-column>
        <el-table-column label="报价数" width="90">
          <template #default="{ row }">{{ (row.offers || []).length }}</template>
        </el-table-column>
        <el-table-column label="最低单价" width="150">
          <template #default="{ row }">{{ lowestPriceText(row) }}</template>
        </el-table-column>
      </el-table>

      <div v-if="!loading && !lines.length" class="bc-empty">
        <AppIcon name="clipboard" size="lg" />
        <p>暂无报价对比数据</p>
      </div>

      <div class="bc-summary">
        <span>响应数：{{ summaryData.responseCount }}</span>
        <span class="bc-summary__sep">|</span>
        <span>行数：{{ summaryData.lineCount }}</span>
        <span class="bc-summary__sep">|</span>
        <span>已授标总量：{{ summaryData.awardedQtyTotal }}</span>
      </div>
    </template>

    <AwardDialog
      v-model:visible="awardVisible"
      :negotiation-id="negotiationId"
      :comparison="comparison"
      @success="handleAwardSuccess"
    />
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import AppButton from '../AppButton/AppButton.vue'
import AppIcon from '../AppIcon/AppIcon.vue'
import AwardDialog from './AwardDialog.vue'
import { apiV2 } from '@/utils/httpClient'

defineOptions({ name: 'BidComparison' })

const props = defineProps({
  negotiationId: { type: Number, required: true },
  negotiation: { type: Object, default: null },
})

const emit = defineEmits(['updated'])

const comparison = ref(null)
const loading = ref(false)
const sealed = ref(false)
const actionLoading = ref('')
const awardVisible = ref(false)

const STATUS_LABELS = Object.freeze({
  draft: '草稿',
  published: '已发布',
  closed: '已关闭',
  evaluating: '评估中',
  awarded: '已授标',
  cancelled: '已取消',
})

const STATUS_TAG_TYPES = Object.freeze({
  draft: 'info',
  published: 'success',
  closed: 'warning',
  evaluating: 'warning',
  awarded: 'success',
  cancelled: 'danger',
})

const VISIBILITY_LABELS = Object.freeze({
  sealed: '密封报价',
  open: '公开报价',
})

const OUTCOME_LABELS = Object.freeze({
  full: '整体授标',
  partial: '部分授标',
  single: '单一供应商',
  multi: '多家供应商',
  none: '不授标',
})

const negotiationInfo = computed(() => comparison.value?.negotiation || props.negotiation || {})
const lines = computed(() => comparison.value?.lines || [])
const responses = computed(() => comparison.value?.responses || [])

const status = computed(() => negotiationInfo.value.status || '')
const statusLabel = computed(() => STATUS_LABELS[status.value] || status.value || '—')
const statusTagType = computed(() => STATUS_TAG_TYPES[status.value] || 'info')
const visibilityLabel = computed(() => (
  VISIBILITY_LABELS[negotiationInfo.value.visibility_mode] || negotiationInfo.value.visibility_mode || '—'
))
const outcomeLabel = computed(() => (
  OUTCOME_LABELS[negotiationInfo.value.award_outcome] || negotiationInfo.value.award_outcome || '—'
))
const canCancel = computed(() => ['draft', 'published', 'closed', 'evaluating'].includes(status.value))
const canConvertToRfq = computed(() => (
  ['closed', 'evaluating'].includes(status.value)
  && negotiationInfo.value.negotiation_type === 'rfi'
))

const summaryData = computed(() => {
  const summary = comparison.value?.summary || {}
  return {
    responseCount: summary.response_count ?? responses.value.length,
    lineCount: summary.line_count ?? lines.value.length,
    awardedQtyTotal: summary.awarded_qty_total ?? 0,
  }
})

function emptyText(value, fallback = '—') {
  return value === null || value === undefined || value === '' ? fallback : value
}

function formatPrice(value) {
  if (value === null || value === undefined || value === '') return '—'
  const num = Number(value)
  return Number.isNaN(num) ? String(value) : num.toFixed(2)
}

function formatDate(value) {
  if (!value) return '—'
  return String(value).replace('T', ' ').slice(0, 16)
}

function lowestOffer(line) {
  let best = null
  for (const offer of line.offers || []) {
    const price = Number(offer.unit_price)
    if (Number.isNaN(price)) continue
    if (!best || price < best.price) best = { price, offer }
  }
  return best
}

function lowestPriceText(line) {
  const best = lowestOffer(line)
  if (!best) return '—'
  const currency = best.offer.currency || negotiationInfo.value.currency || ''
  const name = best.offer.supplier_name ? `（${best.offer.supplier_name}）` : ''
  return `${best.price.toFixed(2)} ${currency}${name}`
}

function isBestOffer(line, offer) {
  const best = lowestOffer(line)
  return !!best && best.offer === offer
}

function isSealedError(res) {
  return res?.httpStatus === 403
    || res?.errorCode === 'FORBIDDEN'
    || res?.businessCode === 'FORBIDDEN'
    || res?.code === 'FORBIDDEN'
}

async function load() {
  if (!props.negotiationId) return
  loading.value = true
  sealed.value = false
  try {
    const res = await apiV2.get(`/supplier-sourcing/negotiations/${props.negotiationId}/comparison`)
    if (!res.success) {
      comparison.value = null
      if (isSealedError(res)) {
        sealed.value = true
      } else {
        ElMessage.error(res.message || '加载报价对比失败')
      }
      return
    }
    comparison.value = res.data || null
  } finally {
    loading.value = false
  }
}

async function runAction(path, successMessage, body) {
  actionLoading.value = path
  try {
    const res = await apiV2.post(`/supplier-sourcing/negotiations/${props.negotiationId}/${path}`, body)
    if (!res.success) {
      ElMessage.error(res.message || '操作失败')
      return false
    }
    ElMessage.success(successMessage)
    await load()
    return true
  } finally {
    actionLoading.value = ''
  }
}

function handlePublish() {
  runAction('publish', '已发布')
}

async function handleClose() {
  try {
    await ElMessageBox.confirm('关闭后将停止接收报价，确定关闭该谈判吗？', '关闭谈判', {
      type: 'warning',
      confirmButtonText: '关闭',
      cancelButtonText: '取消',
    })
  } catch (_) {
    return
  }
  runAction('close', '已关闭')
}

function handleStartEvaluation() {
  runAction('evaluation/start', '已开始评估')
}

function handleConvertToRfq() {
  runAction('convert-to-rfq', '已转为 RFQ')
}

async function handleCancel() {
  let reason
  try {
    const result = await ElMessageBox.prompt('请输入取消原因', '取消谈判', {
      confirmButtonText: '确认取消',
      cancelButtonText: '返回',
      inputType: 'textarea',
      inputValidator: (value) => (value && value.trim() ? true : '请输入取消原因'),
    })
    reason = result.value.trim()
  } catch (_) {
    return
  }
  runAction('cancel', '已取消', { reason })
}

function handleAwardSuccess() {
  load()
  emit('updated')
}

watch(() => props.negotiationId, load, { immediate: true })
</script>

<style scoped>
.bid-comparison {
  padding: var(--spacing-sm, 8px) 0;
  min-height: 120px;
}
.bc-statusbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--spacing-sm, 8px);
  padding: var(--spacing-sm, 8px) var(--spacing-md, 12px);
  margin-bottom: var(--spacing-sm, 8px);
  background: var(--color-bg-secondary, #f5f7fa);
  border: 1px solid var(--color-border-light, #f0f0f0);
  border-radius: 4px;
}
.bc-statusbar__items {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--spacing-md, 12px) var(--spacing-lg, 20px);
}
.bc-meta {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs, 4px);
  font-size: var(--font-size-sm, 13px);
}
.bc-meta__label {
  color: var(--color-text-secondary, #6b7280);
}
.bc-meta__value {
  color: var(--color-text-primary, #333333);
  font-weight: 500;
}
.bc-statusbar__actions {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs, 4px);
}
.bc-table {
  width: 100%;
}
.bc-offers {
  padding: var(--spacing-xs, 4px) var(--spacing-md, 12px);
}
.bc-offers__empty {
  padding: var(--spacing-sm, 8px) 0;
  color: var(--color-text-placeholder, #9ca3af);
  font-size: var(--font-size-sm, 13px);
}
.bc-best {
  color: #047857;
  font-weight: 600;
}
.bc-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--spacing-xs, 4px);
  padding: var(--spacing-lg, 20px) 0;
  color: var(--color-text-secondary, #6b7280);
  font-size: var(--font-size-sm, 13px);
}
.bc-summary {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm, 8px);
  padding: var(--spacing-sm, 8px) 0 0;
  color: var(--color-text-secondary, #6b7280);
  font-size: var(--font-size-sm, 13px);
}
.bc-summary__sep {
  color: var(--color-border, #e8e8e8);
}
</style>
