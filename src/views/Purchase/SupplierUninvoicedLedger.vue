<template>
  <PageShell title="供应商待开票台账">
    <div class="ledger-page">
      <AppCard title="查询条件">
        <div class="filter-grid">
          <label class="filter-item">
            <span class="filter-label">库存组织</span>
            <el-select
              v-model="filters.orgId"
              filterable
              clearable
              placeholder="选择组织"
              :loading="orgLoading"
            >
              <el-option
                v-for="org in orgOptions"
                :key="org.id"
                :label="org.name || `#${org.id}`"
                :value="org.id"
              />
            </el-select>
          </label>

          <label class="filter-item">
            <span class="filter-label">供应商档案</span>
            <el-select
              v-model="filters.supplierAccountId"
              filterable
              clearable
              placeholder="选择供应商"
              :loading="vendorLoading"
            >
              <el-option
                v-for="vendor in vendorOptions"
                :key="vendor.id"
                :label="vendor.name || `#${vendor.id}`"
                :value="vendor.id"
              />
            </el-select>
          </label>

          <label class="filter-item filter-item--wide">
            <span class="filter-label">日期区间</span>
            <el-date-picker
              v-model="filters.dateRange"
              type="daterange"
              value-format="YYYY-MM-DD"
              start-placeholder="开始日期"
              end-placeholder="结束日期"
              style="width: 100%"
            />
          </label>

          <div class="filter-item filter-item--readonly">
            <span class="filter-label">账龄基准日</span>
            <span class="readonly-value">{{ filters.dateRange?.[1] || asOf || '—' }}</span>
          </div>

          <label class="filter-item">
            <span class="filter-label">账龄</span>
            <el-select v-model="filters.aging" multiple collapse-tags placeholder="全部账龄">
              <el-option
                v-for="(label, code) in dicts.aging"
                :key="code"
                :label="label"
                :value="code"
              />
            </el-select>
          </label>

          <label class="filter-item">
            <span class="filter-label">桶</span>
            <el-select v-model="filters.buckets" multiple collapse-tags placeholder="全部桶">
              <el-option
                v-for="bucket in BUCKET_ORDER"
                :key="bucket"
                :label="bucketLabel(bucket)"
                :value="bucket"
              />
            </el-select>
          </label>

          <label class="filter-item">
            <span class="filter-label">关键字</span>
            <el-input
              v-model="filters.keyword"
              clearable
              placeholder="单据号 / 行号"
              @keyup.enter="search(1)"
            />
          </label>

          <div class="filter-item filter-item--switch">
            <span class="filter-label">诊断</span>
            <el-switch
              v-model="filters.includeInactive"
              active-text="含非激活口径行"
              @change="search(1)"
            />
          </div>

          <div class="filter-actions">
            <AppButton variant="primary" size="sm" :loading="loading" @click="search(1)">
              查询
            </AppButton>
            <AppButton
              variant="secondary"
              size="sm"
              :loading="exporting"
              :disabled="!searched"
              @click="exportCsv"
            >
              导出 CSV
            </AppButton>
          </div>
        </div>

        <div v-if="modeSummaryText" class="mode-line">
          匹配模式：{{ modeSummaryText }}
        </div>
      </AppCard>

      <AppCard v-if="lastDraft" class="card-gap">
        <div class="draft-line">
          <span>
            刚生成草稿发票
            <strong>{{ lastDraft.invoice_no || `#${lastDraft.invoice_id}` }}</strong>
            （草稿不占可开票量）
          </span>
          <div class="draft-actions">
            <AppButton
              variant="primary"
              size="sm"
              :loading="draftSubmitting"
              @click="submitLastDraft"
            >
              提交草稿
            </AppButton>
            <AppButton variant="secondary" size="sm" @click="lastDraft = null">
              关闭
            </AppButton>
          </div>
        </div>
      </AppCard>

      <AppCard v-if="metrics.length" title="KPI（按供应商 × 币种，不跨币种合计）" class="card-gap">
        <div class="totals-bar">
          <div
            v-for="item in metrics"
            :key="`${item.supplier_account_id}-${item.currency_code}`"
            class="total-chip"
          >
            <div class="total-chip-head">
              <el-tag size="small" type="info">
                #{{ item.supplier_account_id || '—' }}
              </el-tag>
              <span class="total-currency">{{ item.currency_code || '—' }}</span>
              <el-tag v-if="item.amount_missing_count" size="small" type="warning">
                {{ item.amount_missing_count }} 行缺估价
              </el-tag>
            </div>
            <div class="total-chip-body">
              <span>{{ item.open_line_count }} 行</span>
              <span>未开票金额 {{ formatAmount(item.open_amount) }}</span>
              <span>可计提 {{ formatAmount(item.accrual_open_amount) }}</span>
              <span :class="{ 'qty-negative': item.aged_90_plus_count }">
                90+ {{ item.aged_90_plus_count }} 行 / {{ formatAmount(item.aged_90_plus_amount) }}
              </span>
              <span v-if="item.draft_row_count">草稿 {{ item.draft_row_count }} 行</span>
            </div>
          </div>
        </div>
        <div class="mode-line">账龄基准日：{{ asOf || '—' }}</div>
      </AppCard>

      <AppCard v-if="totals.length" title="合计（按口径 × 桶 × 币种，不跨组合并）" class="card-gap">
        <div class="totals-bar">
          <div v-for="total in totals" :key="`${total.basis}-${total.bucket}-${total.currency_code}`" class="total-chip">
            <div class="total-chip-head">
              <el-tag size="small" type="info">{{ basisLabel(total.basis) }}</el-tag>
              <el-tag size="small" :type="bucketTagType(total.bucket)">{{ bucketLabel(total.bucket) }}</el-tag>
              <span class="total-currency">{{ total.currency_code || '—' }}</span>
            </div>
            <div class="total-chip-body">
              <span>{{ total.row_count }} 行</span>
              <span>数量 {{ formatQty(total.open_qty) }}</span>
              <span>金额 {{ formatAmount(total.open_amount) }}</span>
              <span v-if="total.amount_missing_count" class="total-warn">
                {{ total.amount_missing_count }} 行缺估价
              </span>
            </div>
          </div>
        </div>
      </AppCard>

      <EmptyState
        v-if="!loading && !rows.length && searched"
        type="box"
        title="暂无台账行"
        description="当前筛选条件下，该供应商没有待开票余量；可切换日期区间或开启诊断口径"
        class="card-gap"
      />

      <AppCard
        v-for="group in bucketGroups"
        :key="group.key"
        :title="group.label"
        class="card-gap"
      >
        <template #extra>
          <el-tag v-if="group.key === 'invoiced_unreceived'" size="small" type="warning">
            不计提应付
          </el-tag>
        </template>

        <el-table :data="group.rows" size="small" border stripe>
          <el-table-column label="单据" min-width="160">
            <template #default="{ row }">
              <span>{{ row.source_doc_no || '—' }}</span>
              <span class="row-sub">#{{ row.source_line_id }}</span>
            </template>
          </el-table-column>
          <el-table-column label="来源" width="130">
            <template #default="{ row }">
              {{ sourceLabel(row.source_object) }}
            </template>
          </el-table-column>
          <el-table-column label="口径" width="90">
            <template #default="{ row }">{{ basisLabel(row.basis) }}</template>
          </el-table-column>
          <el-table-column label="日期" width="110">
            <template #default="{ row }">{{ row.posting_date || row.promised_date || '—' }}</template>
          </el-table-column>
          <el-table-column label="账龄" width="96">
            <template #default="{ row }">
              <el-tag
                v-if="row.aging_bucket && row.aging_bucket !== 'UNASSIGNED'"
                size="small"
                :type="agingTagType(row.aging_bucket)"
              >
                {{ agingLabel(row.aging_bucket) }}
              </el-tag>
              <span v-else class="row-muted">—</span>
            </template>
          </el-table-column>
          <el-table-column label="基础量" width="100" align="right">
            <template #default="{ row }">{{ formatQty(row.base_qty) }}</template>
          </el-table-column>
          <el-table-column label="已消耗" width="100" align="right">
            <template #default="{ row }">{{ formatQty(row.consumed_qty) }}</template>
          </el-table-column>
          <el-table-column label="未开票余量" width="110" align="right">
            <template #default="{ row }">
              <span :class="{ 'qty-negative': Number(row.open_qty) < 0 }">
                {{ formatQty(row.open_qty) }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="单价" width="100" align="right">
            <template #default="{ row }">{{ formatAmount(row.valuation_price) }}</template>
          </el-table-column>
          <el-table-column label="未开票金额" width="120" align="right">
            <template #default="{ row }">
              <span v-if="row.open_amount === null" class="amount-missing">缺估价</span>
              <span v-else>{{ formatAmount(row.open_amount) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="币种" width="80">
            <template #default="{ row }">{{ row.currency_code || '—' }}</template>
          </el-table-column>
          <el-table-column label="计提" width="80">
            <template #default="{ row }">
              <el-tag v-if="Number(row.accrual_eligible) === 1" size="small" type="success">可计提</el-tag>
              <el-tag v-else size="small" type="info">不计提</el-tag>
            </template>
          </el-table-column>
          <el-table-column v-if="filters.includeInactive" label="激活" width="90">
            <template #default="{ row }">
              <el-tag v-if="row.is_active_basis" size="small" type="success">激活</el-tag>
              <el-tag v-else size="small" type="danger">非激活</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="96" fixed="right">
            <template #default="{ row }">
              <AppButton
                v-if="canInvoice(row)"
                variant="primary"
                size="xs"
                @click="openInvoiceDialog(row)"
              >
                开票
              </AppButton>
              <span v-else class="row-muted">{{ invoiceHint(row) }}</span>
            </template>
          </el-table-column>
        </el-table>
      </AppCard>

      <div v-if="total > 0" class="pager">
        <el-pagination
          :current-page="page"
          :page-size="pageSize"
          :page-sizes="[20, 50, 100, 200]"
          :total="total"
          layout="total, sizes, prev, pager, next"
          @current-change="search"
          @size-change="handleSizeChange"
        />
      </div>

      <el-dialog
        v-model="invoiceDialog.visible"
        title="生成草稿采购发票"
        width="520px"
        :close-on-click-modal="false"
        append-to-body
      >
        <div v-if="invoiceDialog.row" class="invoice-dialog">
          <div class="invoice-source">
            <span>{{ invoiceDialog.row.source_doc_no || '—' }}</span>
            <span class="row-sub">#{{ invoiceDialog.row.source_line_id }}</span>
            <el-tag size="small" type="info">{{ sourceLabel(invoiceDialog.row.source_object) }}</el-tag>
          </div>

          <el-form label-width="104px" size="small">
            <el-form-item label="可开票量">
              {{ formatQty(invoiceDialog.preview ? invoiceDialog.preview.open_qty : invoiceDialog.row.open_qty) }}
            </el-form-item>
            <el-form-item label="开票数量">
              <el-input-number
                v-model="invoiceDialog.form.qty"
                :min="0.0001"
                :precision="4"
                :step="1"
                style="width: 100%"
                @change="runInvoicePreview"
              />
            </el-form-item>
            <el-form-item label="单价">
              <el-input-number
                v-model="invoiceDialog.form.unit_price"
                :min="0"
                :precision="6"
                style="width: 100%"
                @change="runInvoicePreview"
              />
            </el-form-item>
            <el-form-item label="发票日期">
              <el-date-picker
                v-model="invoiceDialog.form.invoice_date"
                type="date"
                value-format="YYYY-MM-DD"
                style="width: 100%"
                @change="runInvoicePreview"
              />
            </el-form-item>
            <el-form-item label="供应商发票号">
              <el-input
                v-model="invoiceDialog.form.supplier_invoice_no"
                clearable
                placeholder="选填"
              />
            </el-form-item>
          </el-form>

          <div v-if="invoiceDialog.preview" class="invoice-amounts">
            <span>不含税 {{ formatAmount(invoiceDialog.preview.net_amount) }}</span>
            <span>税额 {{ formatAmount(invoiceDialog.preview.tax_amount) }}</span>
            <span>含税 {{ formatAmount(invoiceDialog.preview.gross_amount) }}</span>
          </div>

          <el-alert
            v-if="invoiceDialog.error"
            :title="invoiceDialog.error"
            type="error"
            :closable="false"
          />
          <el-alert
            v-else
            :title="invoiceDialog.preview && invoiceDialog.preview.note
              ? invoiceDialog.preview.note
              : '草稿不占可开票量，过账并匹配后才扣减'"
            type="info"
            :closable="false"
          />
        </div>

        <template #footer>
          <AppButton variant="secondary" size="sm" @click="invoiceDialog.visible = false">
            取消
          </AppButton>
          <AppButton
            variant="primary"
            size="sm"
            :loading="invoiceDialog.submitting"
            :disabled="!!invoiceDialog.error || !invoiceDialog.preview"
            @click="submitInvoice"
          >
            保存草稿
          </AppButton>
        </template>
      </el-dialog>
    </div>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useMessage } from '@/composables/useMessage'
import { useBoAction } from '@/composables/useBoAction'
import boService from '@/services/boService'
import {
  normalizeOlapResponse,
  queryOlap
} from '@/services/analyticsService'
import {
  exportSupplierUninvoicedLines,
  listSupplierUninvoicedLines
} from '@/services/supplierUninvoicedService'
import { downloadBlob } from '@/utils/httpClient'

const message = useMessage()
const { call: callAction } = useBoAction()

const INVOICE_ACTION_ID = 'supplier_uninvoiced.generate_invoice'
// KPI / 合计唯一来源：分析接口（Spec §6.2 / M3-T0 过滤契约，币种维度不跨币种合并）
const ANALYTICS_OBJECT = 'supplier_uninvoiced_open_line'
const KPI_MEASURES = [
  'line_count',
  'open_amount',
  'accrual_open_amount',
  'amount_missing_count',
  'draft_row_count',
  'aged_90_plus_count',
  'aged_90_plus_amount'
]
const TOTAL_MEASURES = ['line_count', 'open_qty', 'open_amount', 'amount_missing_count']
const ANALYTICS_LIMIT = 500
// line_source_policy.invoice：订单计划 / 收货 / 发货 / 寄售结算行
const INVOICE_SUPPORTED_SOURCES = [
  'purchase_order_schedule',
  'receipt_line',
  'shipment_line',
  'consignment_settlement_line'
]

const BUCKET_ORDER = ['uninvoiced_receipt', 'ordered_unreceived', 'invoiced_unreceived']
// 桶 / 账龄标签唯一来源为接口 dicts，页面不再本地维护文案
const dicts = reactive({ bucket: {}, aging: {} })
const BASIS_LABELS = {
  po: '订单',
  receipt: '收货',
  shipment: '发货',
  consignment: '寄售'
}
const SOURCE_LABELS = {
  purchase_order_schedule: '采购订单行',
  receipt_line: '收货行',
  shipment_line: '发货行',
  consignment_settlement_line: '寄售结算行'
}

const filters = reactive({
  orgId: null,
  supplierAccountId: null,
  dateRange: defaultRange(),
  buckets: [],
  aging: [],
  keyword: '',
  includeInactive: false
})

const orgOptions = ref([])
const vendorOptions = ref([])
const orgLoading = ref(false)
const vendorLoading = ref(false)

const rows = ref([])
const totals = ref([])
const metrics = ref([])
const asOf = ref('')
const modeSummary = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(50)
const loading = ref(false)
const exporting = ref(false)
const searched = ref(false)
const lastDraft = ref(null)
const draftSubmitting = ref(false)

const invoiceDialog = reactive({
  visible: false,
  row: null,
  submitting: false,
  error: '',
  preview: null,
  form: {
    qty: null,
    unit_price: null,
    invoice_date: '',
    supplier_invoice_no: ''
  }
})

const bucketGroups = computed(() =>
  BUCKET_ORDER
    .map((key) => ({
      key,
      label: bucketLabel(key),
      rows: rows.value.filter((row) => row.bucket === key)
    }))
    .filter((group) => group.rows.length > 0)
)

const modeSummaryText = computed(() =>
  modeSummary.value
    .map((item) => `#${item.supplier_account_id || '默认'} ${item.match_mode}（${BASIS_LABELS[item.active_basis] || item.active_basis}口径）`)
    .join('；')
)

function defaultRange() {
  const now = new Date()
  const first = new Date(now.getFullYear(), now.getMonth(), 1)
  return [formatDate(first), formatDate(now)]
}

function formatDate(date) {
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

function basisLabel(value) {
  return BASIS_LABELS[value] || value || '—'
}

function sourceLabel(value) {
  return SOURCE_LABELS[value] || value || '—'
}

function bucketTagType(bucket) {
  if (bucket === 'invoiced_unreceived') return 'warning'
  if (bucket === 'ordered_unreceived') return ''
  return 'success'
}

function bucketLabel(value) {
  return dicts.bucket[value] || value || '—'
}

function agingLabel(value) {
  return dicts.aging[value] || value || '—'
}

function agingTagType(value) {
  return value === '90+' ? 'danger' : ''
}

function formatQty(value) {
  if (value === null || value === undefined || value === '') return '—'
  return Number(value).toLocaleString('zh-CN', { maximumFractionDigits: 4 })
}

function formatAmount(value) {
  if (value === null || value === undefined || value === '') return '—'
  return Number(value).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  })
}

function todayStr() {
  return formatDate(new Date())
}

function canInvoice(row) {
  return INVOICE_SUPPORTED_SOURCES.includes(row.source_object) && Number(row.open_qty) > 0
}

function invoiceHint(row) {
  if (row.source_object === 'shipment_line') return '按发运量开票（计划量）'
  return '—'
}

function buildInvoicePayload(dryRun) {
  const form = invoiceDialog.form
  return {
    source_object: invoiceDialog.row.source_object,
    source_line_id: invoiceDialog.row.source_line_id,
    qty: form.qty,
    unit_price: form.unit_price,
    invoice_date: form.invoice_date,
    supplier_invoice_no: form.supplier_invoice_no.trim() || undefined,
    dry_run: dryRun
  }
}

async function runInvoicePreview() {
  if (!invoiceDialog.row) return
  invoiceDialog.error = ''
  invoiceDialog.preview = null
  const res = await callAction(INVOICE_ACTION_ID, buildInvoicePayload(true))
  if (!res.success) {
    invoiceDialog.error = res.message || '预填校验失败'
    return
  }
  invoiceDialog.preview = res.data || null
}

function openInvoiceDialog(row) {
  invoiceDialog.row = row
  invoiceDialog.error = ''
  invoiceDialog.preview = null
  invoiceDialog.form.qty = Number(row.open_qty)
  invoiceDialog.form.unit_price = row.valuation_price === null || row.valuation_price === undefined
    ? null
    : Number(row.valuation_price)
  invoiceDialog.form.invoice_date = todayStr()
  invoiceDialog.form.supplier_invoice_no = ''
  invoiceDialog.visible = true
  runInvoicePreview()
}

async function submitInvoice() {
  if (!invoiceDialog.row || invoiceDialog.submitting) return
  invoiceDialog.submitting = true
  invoiceDialog.error = ''
  try {
    const res = await callAction(INVOICE_ACTION_ID, buildInvoicePayload(false))
    if (!res.success) {
      invoiceDialog.error = res.message || '生成草稿失败'
      return
    }
    const data = res.data || {}
    message.success(`已生成草稿发票 ${data.invoice_no || `#${data.invoice_id}`}（草稿不占可开票量）`)
    lastDraft.value = data.invoice_id
      ? { invoice_id: data.invoice_id, invoice_no: data.invoice_no }
      : null
    invoiceDialog.visible = false
    await search(page.value)
  } finally {
    invoiceDialog.submitting = false
  }
}

async function submitLastDraft() {
  if (!lastDraft.value || draftSubmitting.value) return
  draftSubmitting.value = true
  try {
    const draft = lastDraft.value
    const res = await callAction('vendor_invoice.submit', { id: draft.invoice_id })
    if (!res.success) {
      message.error(res.message || '提交草稿失败')
      return
    }
    message.success(`草稿 ${draft.invoice_no || `#${draft.invoice_id}`} 已提交`)
    lastDraft.value = null
    await search(page.value)
  } finally {
    draftSubmitting.value = false
  }
}

async function loadOptions() {
  orgLoading.value = true
  vendorLoading.value = true
  try {
    const [orgRes, vendorRes] = await Promise.all([
      boService.query('org', { page_size: 200 }),
      boService.query('vendor_account', { page_size: 200 })
    ])
    orgOptions.value = orgRes?.success ? (orgRes.data?.items || []) : []
    vendorOptions.value = vendorRes?.success ? (vendorRes.data?.items || []) : []
    if (!filters.orgId && orgOptions.value.length === 1) {
      filters.orgId = orgOptions.value[0].id
    }
  } finally {
    orgLoading.value = false
    vendorLoading.value = false
  }
}

function validateFilters() {
  if (!filters.orgId) {
    message.warning('请选择库存组织')
    return false
  }
  if (!filters.supplierAccountId) {
    message.warning('请选择供应商档案')
    return false
  }
  if (!filters.dateRange || filters.dateRange.length !== 2) {
    message.warning('请选择日期区间')
    return false
  }
  return true
}

/** 列表 / 导出共用的筛选参数（导出不带分页，后端循环取全量）。 */
function queryParams() {
  return {
    org_id: filters.orgId,
    supplier_account_id: filters.supplierAccountId,
    date_from: filters.dateRange[0],
    date_to: filters.dateRange[1],
    as_of: filters.dateRange[1],
    bucket: filters.buckets.join(',') || undefined,
    aging: filters.aging.join(',') || undefined,
    keyword: filters.keyword.trim() || undefined,
    include_inactive: filters.includeInactive ? 1 : undefined
  }
}

function round6(value) {
  const num = Number(value)
  if (!Number.isFinite(num)) return 0
  return Math.round(num * 1e6) / 1e6
}

/** include_inactive=false 时，后端只保留供应商当前口径行（MODE_BASIS 映射）。 */
function activeBasisOf(summary = []) {
  const accountId = String(filters.supplierAccountId ?? '')
  const entry = summary.find(
    (item) => String(item.supplier_account_id ?? '') === accountId
  ) || summary[0]
  return entry?.active_basis || ''
}

/** 台账筛选 → 分析接口过滤文法（§6.2：标量=eq，对象={op: value}）。 */
function analyticsFilters(summary) {
  const result = {
    org_id: filters.orgId,
    supplier_account_id: filters.supplierAccountId,
    ledger_date: { gte: filters.dateRange[0], lte: filters.dateRange[1] },
    as_of: filters.dateRange[1]
  }
  if (filters.buckets.length) result.bucket = { in: [...filters.buckets] }
  if (filters.aging.length) result.aging_bucket = { in: [...filters.aging] }
  const keyword = filters.keyword.trim()
  if (keyword) result.search = keyword
  const basis = filters.includeInactive ? '' : activeBasisOf(summary)
  if (basis) result.basis = basis
  return result
}

function toKpiRow(row) {
  return {
    supplier_account_id: row.supplier_account_id,
    currency_code: row.currency_code,
    open_line_count: Number(row.line_count || 0),
    open_amount: round6(row.open_amount),
    accrual_open_amount: round6(row.accrual_open_amount),
    amount_missing_count: Number(row.amount_missing_count || 0),
    draft_row_count: Number(row.draft_row_count || 0),
    aged_90_plus_count: Number(row.aged_90_plus_count || 0),
    aged_90_plus_amount: round6(row.aged_90_plus_amount)
  }
}

function toTotalRow(row) {
  return {
    basis: row.basis,
    bucket: row.bucket,
    currency_code: row.currency_code,
    row_count: Number(row.line_count || 0),
    open_qty: round6(row.open_qty),
    open_amount: round6(row.open_amount),
    amount_missing_count: Number(row.amount_missing_count || 0)
  }
}

/** KPI / 合计改由分析接口聚合（与 /list 明细同筛选口径）。 */
async function loadAnalytics(summary) {
  const filterPayload = analyticsFilters(summary)
  try {
    const [kpiRes, totalsRes] = await Promise.all([
      queryOlap(ANALYTICS_OBJECT, {
        dimensions: ['supplier_account_id', 'currency_code'],
        measures: KPI_MEASURES,
        filters: filterPayload,
        limit: ANALYTICS_LIMIT
      }),
      queryOlap(ANALYTICS_OBJECT, {
        dimensions: ['basis', 'bucket', 'currency_code'],
        measures: TOTAL_MEASURES,
        filters: filterPayload,
        limit: ANALYTICS_LIMIT
      })
    ])
    const kpi = normalizeOlapResponse(kpiRes)
    const grouped = normalizeOlapResponse(totalsRes)
    if (!kpi.ok || !grouped.ok) {
      metrics.value = []
      totals.value = []
      message.error((kpi.error || grouped.error)?.message || '分析汇总加载失败')
      return
    }
    metrics.value = kpi.rows.map(toKpiRow).sort(
      (a, b) => Number(a.supplier_account_id || 0) - Number(b.supplier_account_id || 0)
        || String(a.currency_code || '').localeCompare(String(b.currency_code || ''))
    )
    totals.value = grouped.rows.map(toTotalRow).sort(
      (a, b) => String(a.basis || '').localeCompare(String(b.basis || ''))
        || String(a.bucket || '').localeCompare(String(b.bucket || ''))
        || String(a.currency_code || '').localeCompare(String(b.currency_code || ''))
    )
  } catch (err) {
    metrics.value = []
    totals.value = []
    message.error(err?.message || '分析汇总加载失败')
  }
}

/** 导出当前筛选条件下的全量台账 CSV。 */
async function exportCsv() {
  if (!validateFilters()) return

  exporting.value = true
  try {
    const res = await exportSupplierUninvoicedLines(queryParams())
    if (!res || res.success === false) {
      message.error(res?.message || '导出失败')
      return
    }
    const blob = res.data instanceof Blob ? res.data : new Blob([res.data])
    downloadBlob(blob, `供应商待开票台账_${filters.dateRange[1]}.csv`)
    message.success(`已导出 ${total.value} 行`)
  } finally {
    exporting.value = false
  }
}

async function search(nextPage = 1) {
  if (!validateFilters()) return

  page.value = nextPage
  loading.value = true
  try {
    const res = await listSupplierUninvoicedLines({
      ...queryParams(),
      page: page.value,
      page_size: pageSize.value
    })
    searched.value = true
    if (!res.success) {
      message.error(res.message || '查询失败')
      rows.value = []
      totals.value = []
      metrics.value = []
      total.value = 0
      return
    }
    const data = res.data || {}
    rows.value = data.items || []
    modeSummary.value = data.mode_summary || []
    dicts.bucket = data.dicts?.bucket || {}
    dicts.aging = data.dicts?.aging || {}
    asOf.value = data.as_of || ''
    total.value = data.total || 0
    await loadAnalytics(modeSummary.value)
  } finally {
    loading.value = false
  }
}

function handleSizeChange(size) {
  pageSize.value = size
  search(1)
}

onMounted(loadOptions)
</script>

<style scoped>
.ledger-page {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.filter-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 16px;
  align-items: flex-end;
}

.filter-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 180px;
}

.filter-item--wide {
  min-width: 280px;
}

.filter-item--switch {
  flex-direction: row;
  align-items: center;
  gap: 8px;
  min-width: auto;
}

.filter-item--readonly {
  min-width: auto;
}

.readonly-value {
  font-size: 13px;
  color: var(--text-regular, #606266);
  line-height: 32px;
}

.draft-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
}

.draft-actions {
  display: flex;
  gap: 8px;
}

.filter-label {
  font-size: 12px;
  color: var(--text-secondary, #909399);
}

.filter-actions {
  display: flex;
  gap: 8px;
  padding-bottom: 2px;
}

.mode-line {
  margin-top: 10px;
  font-size: 12px;
  color: var(--text-secondary, #909399);
}

.card-gap {
  margin-top: 12px;
}

.totals-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.total-chip {
  border: 1px solid var(--border-color, #ebeef5);
  border-radius: 6px;
  padding: 8px 10px;
  min-width: 220px;
}

.total-chip-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}

.total-currency {
  font-size: 12px;
  color: var(--text-secondary, #909399);
}

.total-chip-body {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
}

.total-warn {
  color: #e6a23c;
}

.row-sub {
  margin-left: 6px;
  font-size: 12px;
  color: var(--text-secondary, #909399);
}

.qty-negative {
  color: #f56c6c;
  font-weight: 600;
}

.amount-missing {
  color: #e6a23c;
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

.row-muted {
  font-size: 12px;
  color: var(--text-secondary, #909399);
}

.invoice-source {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

.invoice-amounts {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  margin-bottom: 10px;
  font-size: 13px;
  color: var(--text-regular, #606266);
}
</style>