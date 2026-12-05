<template>
  <el-dialog
    :model-value="visible"
    title="授标"
    width="960px"
    :close-on-click-modal="false"
    class="award-dialog"
    @update:model-value="(val) => emit('update:visible', val)"
  >
    <div v-if="!lineList.length" class="ad-empty">暂无可授标的谈判行</div>

    <div v-for="line in lineList" :key="line.negotiation_line_id" class="ad-line">
      <div class="ad-line__header">
        <span class="ad-line__no">行 {{ line.line_no }}</span>
        <span class="ad-line__desc">{{ line.description || '—' }}</span>
        <span class="ad-line__qty">需求 {{ emptyText(line.qty) }} {{ line.uom || '' }}</span>
        <span class="ad-line__remaining">剩余可授标 {{ remainingOf(line) }}</span>
      </div>
      <el-table :data="line.offers || []" size="small" border>
        <el-table-column width="48">
          <template #default="{ row }">
            <el-checkbox
              :model-value="formOf(row).checked"
              @update:model-value="(val) => toggle(row, line, val)"
            />
          </template>
        </el-table-column>
        <el-table-column prop="supplier_name" label="供应商" min-width="140">
          <template #default="{ row }">{{ row.supplier_name || '—' }}</template>
        </el-table-column>
        <el-table-column label="单价" width="110">
          <template #default="{ row }">{{ formatPrice(row.unit_price) }}</template>
        </el-table-column>
        <el-table-column label="币种" width="80">
          <template #default="{ row }">{{ row.currency || comparison?.negotiation?.currency || '—' }}</template>
        </el-table-column>
        <el-table-column label="MOQ" width="80">
          <template #default="{ row }">{{ emptyText(row.moq) }}</template>
        </el-table-column>
        <el-table-column label="交期(天)" width="90">
          <template #default="{ row }">{{ emptyText(row.lead_time_days) }}</template>
        </el-table-column>
        <el-table-column label="已授标" width="90">
          <template #default="{ row }">{{ emptyText(row.awarded_qty, '0') }}</template>
        </el-table-column>
        <el-table-column label="本次授标量" width="140">
          <template #default="{ row }">
            <el-input-number
              v-model="formOf(row).qty"
              :min="0"
              :step="1"
              size="small"
              :disabled="!formOf(row).checked"
              controls-position="right"
            />
          </template>
        </el-table-column>
        <el-table-column label="授标理由" min-width="160">
          <template #default="{ row }">
            <el-input
              v-model="formOf(row).reason"
              size="small"
              placeholder="可选"
              :disabled="!formOf(row).checked"
            />
          </template>
        </el-table-column>
      </el-table>
    </div>

    <template #footer>
      <el-button @click="emit('update:visible', false)">取消</el-button>
      <el-button type="primary" :loading="submitting" @click="handleSubmit">提交授标</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { apiV2 } from '@/utils/httpClient'

defineOptions({ name: 'AwardDialog' })

const props = defineProps({
  visible: { type: Boolean, default: false },
  negotiationId: { type: Number, required: true },
  comparison: { type: Object, default: null },
  mode: { type: String, default: 'partial' },
})

const emit = defineEmits(['success', 'update:visible'])

const forms = reactive({})
const submitting = ref(false)

const lineList = computed(() => props.comparison?.lines || [])

function emptyText(value, fallback = '—') {
  return value === null || value === undefined || value === '' ? fallback : value
}

function formatPrice(value) {
  if (value === null || value === undefined || value === '') return '—'
  const num = Number(value)
  return Number.isNaN(num) ? String(value) : num.toFixed(2)
}

function formKey(offer) {
  return String(offer.response_line_id)
}

function remainingOf(line) {
  const qty = Number(line.qty) || 0
  const awarded = (line.offers || []).reduce((sum, offer) => sum + (Number(offer.awarded_qty) || 0), 0)
  return Math.max(qty - awarded, 0)
}

function formOf(offer) {
  const key = formKey(offer)
  if (!forms[key]) {
    forms[key] = { checked: false, qty: 0, reason: '' }
  }
  return forms[key]
}

function toggle(offer, line, checked) {
  const form = formOf(offer)
  form.checked = checked === true
  if (form.checked && !(Number(form.qty) > 0)) {
    form.qty = remainingOf(line)
  }
}

function initForms() {
  Object.keys(forms).forEach((key) => delete forms[key])
  for (const line of lineList.value) {
    const remaining = remainingOf(line)
    for (const offer of line.offers || []) {
      forms[formKey(offer)] = { checked: false, qty: remaining, reason: '' }
    }
  }
}

function collectAwards() {
  const awards = []
  for (const line of lineList.value) {
    const lineQty = Number(line.qty) || 0
    let lineTotal = 0
    for (const offer of line.offers || []) {
      const form = formOf(offer)
      if (!form.checked) continue
      const qty = Number(form.qty)
      if (!(qty > 0)) {
        return { error: `行 ${line.line_no}：授标数量必须大于 0` }
      }
      lineTotal += qty
      awards.push({
        response_line_id: offer.response_line_id,
        awarded_qty: qty,
        award_reason: form.reason ? String(form.reason).trim() : undefined,
      })
    }
    if (!props.comparison?.allow_over_award && lineTotal > lineQty) {
      return { error: `行 ${line.line_no}：授标合计 ${lineTotal} 超过需求数量 ${lineQty}` }
    }
  }
  if (!awards.length) {
    return { error: '请至少选择一条报价' }
  }
  return { awards }
}

async function handleSubmit() {
  const { awards, error } = collectAwards()
  if (error) {
    ElMessage.warning(error)
    return
  }
  submitting.value = true
  try {
    const body = { awards }
    if (props.mode) body.award_outcome = props.mode
    const res = await apiV2.post(`/supplier-sourcing/negotiations/${props.negotiationId}/award`, body)
    if (!res.success) {
      ElMessage.error(res.message || '授标失败')
      return
    }
    ElMessage.success('授标成功')
    emit('success')
    emit('update:visible', false)
  } finally {
    submitting.value = false
  }
}

watch(
  () => [props.visible, props.comparison],
  () => {
    if (props.visible) initForms()
  },
  { immediate: true },
)
</script>

<style scoped>
.ad-empty {
  padding: var(--spacing-lg, 20px) 0;
  text-align: center;
  color: var(--color-text-secondary, #6b7280);
  font-size: var(--font-size-sm, 13px);
}
.ad-line {
  margin-bottom: var(--spacing-md, 12px);
}
.ad-line:last-child {
  margin-bottom: 0;
}
.ad-line__header {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: var(--spacing-sm, 8px);
  padding: var(--spacing-xs, 4px) 0;
  font-size: var(--font-size-sm, 13px);
}
.ad-line__no {
  font-weight: 600;
  color: var(--color-text-primary, #333333);
}
.ad-line__desc {
  flex: 1;
  min-width: 160px;
  color: var(--color-text-primary, #333333);
}
.ad-line__qty,
.ad-line__remaining {
  color: var(--color-text-secondary, #6b7280);
}
</style>
