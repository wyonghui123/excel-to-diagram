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

          <label class="filter-item">
            <span class="filter-label">桶</span>
            <el-select v-model="filters.buckets" multiple collapse-tags placeholder="全部桶">
              <el-option
                v-for="bucket in BUCKET_ORDER"
                :key="bucket"
                :label="BUCKET_LABELS[bucket]"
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
          </div>
        </div>

        <div v-if="modeSummaryText" class="mode-line">
          匹配模式：{{ modeSummaryText }}
        </div>
      </AppCard>

      <AppCard v-if="totals.length" title="合计（按口径 × 桶 × 币种，不跨组合并）" class="card-gap">
        <div class="totals-bar">
          <div v-for="total in totals" :key="`${total.basis}-${total.bucket}-${total.currency_code}`" class="total-chip">
            <div class="total-chip-head">
              <el-tag size="small" type="info">{{ basisLabel(total.basis) }}</el-tag>
              <el-tag size="small" :type="bucketTagType(total.bucket)">{{ BUCKET_LABELS[total.bucket] || total.bucket }}</el-tag>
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
    </div>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useMessage } from '@/composables/useMessage'
import boService from '@/services/boService'
import { listSupplierUninvoicedLines } from '@/services/supplierUninvoicedService'

const message = useMessage()

const BUCKET_ORDER = ['uninvoiced_receipt', 'ordered_unreceived', 'invoiced_unreceived']
const BUCKET_LABELS = {
  uninvoiced_receipt: '已收货未开票',
  ordered_unreceived: '已订购未收货',
  invoiced_unreceived: '已开票未收货（负余量）'
}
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
  keyword: '',
  includeInactive: false
})

const orgOptions = ref([])
const vendorOptions = ref([])
const orgLoading = ref(false)
const vendorLoading = ref(false)

const rows = ref([])
const totals = ref([])
const modeSummary = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(50)
const loading = ref(false)
const searched = ref(false)

const bucketGroups = computed(() =>
  BUCKET_ORDER
    .map((key) => ({
      key,
      label: BUCKET_LABELS[key],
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

async function search(nextPage = 1) {
  if (!filters.orgId) {
    message.warning('请选择库存组织')
    return
  }
  if (!filters.supplierAccountId) {
    message.warning('请选择供应商档案')
    return
  }
  if (!filters.dateRange || filters.dateRange.length !== 2) {
    message.warning('请选择日期区间')
    return
  }

  page.value = nextPage
  loading.value = true
  try {
    const res = await listSupplierUninvoicedLines({
      org_id: filters.orgId,
      supplier_account_id: filters.supplierAccountId,
      date_from: filters.dateRange[0],
      date_to: filters.dateRange[1],
      bucket: filters.buckets.join(',') || undefined,
      keyword: filters.keyword.trim() || undefined,
      include_inactive: filters.includeInactive ? 1 : undefined,
      page: page.value,
      page_size: pageSize.value
    })
    searched.value = true
    if (!res.success) {
      message.error(res.message || '查询失败')
      rows.value = []
      totals.value = []
      total.value = 0
      return
    }
    const data = res.data || {}
    rows.value = data.items || []
    totals.value = data.totals || []
    modeSummary.value = data.mode_summary || []
    total.value = data.total || 0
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
</style>