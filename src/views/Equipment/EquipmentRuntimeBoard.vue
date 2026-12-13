<template>
  <PageShell title="设备运行时">
    <div class="runtime-page">
      <AppCard title="查询条件">
        <div class="filter-grid">
          <label class="filter-item">
            <span class="filter-label">统计区间</span>
            <el-date-picker
              v-model="dateRange"
              type="daterange"
              value-format="YYYY-MM-DD"
              start-placeholder="开始日期"
              end-placeholder="结束日期"
              style="width: 100%"
            />
          </label>

          <label class="filter-item">
            <span class="filter-label">库存组织 ID</span>
            <el-input
              v-model="orgId"
              clearable
              placeholder="留空 = 全部组织"
              @keyup.enter="load"
            />
          </label>

          <label class="filter-item">
            <span class="filter-label">运行状态</span>
            <el-select v-model="statusFilter" clearable placeholder="全部状态">
              <el-option
                v-for="(label, code) in STATUS_LABELS"
                :key="code"
                :label="label"
                :value="code"
              />
            </el-select>
          </label>

          <label class="filter-item">
            <span class="filter-label">产线 / 工作中心</span>
            <el-select v-model="groupId" clearable filterable placeholder="选择资源组">
              <el-option
                v-for="group in groupOptions"
                :key="group.id"
                :label="group.name || group.code || `#${group.id}`"
                :value="group.id"
              />
            </el-select>
          </label>

          <div class="filter-actions">
            <AppButton variant="primary" size="sm" :loading="loading" @click="load">
              查询
            </AppButton>
          </div>
        </div>
        <div v-if="windowText" class="window-line">
          统计区间：{{ windowText }} · 口径 {{ formulaVersion }} · 可用率按非计划停机扣减
        </div>
      </AppCard>

      <AppCard v-if="rows.length" title="概览" class="card-gap">
        <div class="kpi-grid">
          <div class="kpi-item">
            <span class="kpi-label">设备数</span>
            <span class="kpi-value">{{ summary.equipmentCount }}</span>
          </div>
          <div class="kpi-item">
            <span class="kpi-label">运行中</span>
            <span class="kpi-value">{{ summary.runningCount }}</span>
          </div>
          <div class="kpi-item">
            <span class="kpi-label">进行中停机</span>
            <span class="kpi-value kpi-value--warn">{{ summary.openCount }}</span>
          </div>
          <div class="kpi-item">
            <span class="kpi-label">非计划停机（分钟）</span>
            <span class="kpi-value">{{ summary.unplannedMinutes }}</span>
          </div>
          <div class="kpi-item">
            <span class="kpi-label">平均可用率</span>
            <span class="kpi-value">{{ summary.availabilityText }}</span>
          </div>
        </div>
      </AppCard>

      <AppCard v-if="groupKpi" title="产线可用率" class="card-gap">
        <div class="window-line">
          {{ groupKpi.group_name || `资源组 #${groupKpi.group_id}` }} ·
          {{ groupKpi.from }} ~ {{ groupKpi.to }} · 口径 {{ groupKpi.formula_version }}
        </div>
        <div class="kpi-grid">
          <div class="kpi-item">
            <span class="kpi-label">在线设备</span>
            <span class="kpi-value">{{ groupKpi.equipment_count }}</span>
          </div>
          <div class="kpi-item">
            <span class="kpi-label">非计划停机（分钟）</span>
            <span class="kpi-value">{{ formatMinutes(groupKpi.unplanned_minutes) }}</span>
          </div>
          <div class="kpi-item">
            <span class="kpi-label">停机事件数</span>
            <span class="kpi-value">{{ groupKpi.unplanned_events }}</span>
          </div>
          <div class="kpi-item">
            <span class="kpi-label">MTTR（分钟）</span>
            <span class="kpi-value">{{ formatMinutes(groupKpi.mttr_minutes) }}</span>
          </div>
          <div class="kpi-item">
            <span class="kpi-label">MTBF（分钟）</span>
            <span class="kpi-value">{{ formatMinutes(groupKpi.mtbf_minutes) }}</span>
          </div>
          <div class="kpi-item">
            <span class="kpi-label">可用率</span>
            <span class="kpi-value">
              {{ groupKpi.unplanned_availability_pct == null
                ? '—' : `${groupKpi.unplanned_availability_pct}%` }}
            </span>
          </div>
          <div class="kpi-item">
            <span class="kpi-label">瓶颈</span>
            <span class="kpi-value">
              {{ groupKpi.bottleneck
                ? `${groupKpi.bottleneck.name || groupKpi.bottleneck.type}（${formatMinutes(groupKpi.bottleneck.unplanned_minutes)} 分钟）`
                : '—' }}
            </span>
          </div>
        </div>
      </AppCard>

      <AppCard title="设备明细" class="card-gap">
        <el-table
          v-loading="loading"
          :data="displayRows"
          stripe
          size="small"
          empty-text="暂无设备数据"
        >
          <el-table-column prop="equipment_no" label="设备编号" min-width="120" />
          <el-table-column prop="name" label="设备名称" min-width="140" />
          <el-table-column label="运行状态" width="110">
            <template #default="{ row }">
              <el-tag :type="statusTagType(row.operational_status)" size="small">
                {{ STATUS_LABELS[row.operational_status] || row.operational_status || '—' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="进行中停机" min-width="200">
            <template #default="{ row }">
              <span v-if="!row.open_downtime" class="muted">—</span>
              <span v-else class="open-downtime">
                {{ row.open_downtime.downtime_no }} ·
                {{ row.open_downtime.start_at }} 起 ·
                已持续 {{ formatMinutes(row.open_downtime.elapsed_minutes) }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="停机（分钟）" width="120" align="right">
            <template #default="{ row }">{{ formatMinutes(row.downtime_minutes) }}</template>
          </el-table-column>
          <el-table-column label="非计划（分钟）" width="130" align="right">
            <template #default="{ row }">{{ formatMinutes(row.unplanned_minutes) }}</template>
          </el-table-column>
          <el-table-column label="换型（分钟）" width="120" align="right">
            <template #default="{ row }">{{ formatMinutes(row.changeover_minutes) }}</template>
          </el-table-column>
          <el-table-column prop="event_count" label="停机次数" width="100" align="right" />
          <el-table-column label="MTTR（分钟）" width="120" align="right">
            <template #default="{ row }">{{ formatMinutes(row.mttr_minutes) }}</template>
          </el-table-column>
          <el-table-column label="MTBF（分钟）" width="120" align="right">
            <template #default="{ row }">{{ formatMinutes(row.mtbf_minutes) }}</template>
          </el-table-column>
          <el-table-column label="可用率" width="100" align="right">
            <template #default="{ row }">
              {{ row.availability_pct == null ? '—' : `${row.availability_pct}%` }}
            </template>
          </el-table-column>
        </el-table>
      </AppCard>
    </div>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useMessage } from '@/composables/useMessage'
import {
  fetchEquipmentRuntimeBoard,
  fetchGroupRuntimeKpi,
  fetchResourceGroupOptions
} from '@/services/domain/D05/equipmentRuntimeService'

const message = useMessage()

// 文案与色调以后端为准：meta/schemas/equipment.yaml 的 operational_status.enum_values
const STATUS_LABELS = {
  RUNNING: '运行',
  IDLE: '空闲',
  SETUP: '换型',
  DOWN: '停机',
  MAINTENANCE: '维保中',
  OFFLINE: '离线'
}

const STATUS_TAG_TYPES = {
  RUNNING: 'success',
  IDLE: 'info',
  SETUP: 'warning',
  DOWN: 'danger',
  MAINTENANCE: 'warning',
  OFFLINE: 'info'
}

function defaultRange() {
  const now = new Date()
  const first = new Date(now.getFullYear(), now.getMonth(), 1)
  const pad = (value) => String(value).padStart(2, '0')
  return [
    `${first.getFullYear()}-${pad(first.getMonth() + 1)}-01`,
    `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
  ]
}

const dateRange = ref(defaultRange())
const orgId = ref('')
const statusFilter = ref('')
const groupId = ref(null)
const groupOptions = ref([])
const groupKpi = ref(null)
const rows = ref([])
const loading = ref(false)
const formulaVersion = ref('p1')
const windowText = ref('')

const displayRows = computed(() => {
  if (!statusFilter.value) return rows.value
  return rows.value.filter((row) => row.operational_status === statusFilter.value)
})

const summary = computed(() => {
  const items = rows.value
  const availability = items
    .map((row) => row.availability_pct)
    .filter((value) => value != null)
  const avg = availability.length
    ? availability.reduce((sum, value) => sum + value, 0) / availability.length
    : null
  return {
    equipmentCount: items.length,
    runningCount: items.filter((row) => row.operational_status === 'RUNNING').length,
    openCount: items.filter((row) => row.open_downtime).length,
    unplannedMinutes: formatMinutes(
      items.reduce((sum, row) => sum + (row.unplanned_minutes || 0), 0)
    ),
    availabilityText: avg == null ? '—' : `${avg.toFixed(2)}%`
  }
})

function statusTagType(status) {
  return STATUS_TAG_TYPES[status] || 'info'
}

function formatMinutes(value) {
  if (value == null || value === '') return '—'
  const number = Number(value)
  if (Number.isNaN(number)) return '—'
  return number % 1 === 0 ? String(number) : number.toFixed(2)
}

async function load() {
  loading.value = true
  try {
    const res = await fetchEquipmentRuntimeBoard({
      org_id: orgId.value === '' ? undefined : Number(orgId.value),
      from: dateRange.value?.[0] ? `${dateRange.value[0]} 00:00:00` : undefined,
      to: dateRange.value?.[1] ? `${dateRange.value[1]} 23:59:59` : undefined
    })
    if (!res.success) {
      message.error(res.message || '查询失败')
      rows.value = []
      return
    }
    const data = res.data || {}
    rows.value = data.items || []
    formulaVersion.value = data.formula_version || 'p1'
    windowText.value = data.from && data.to ? `${data.from} ~ ${data.to}` : ''
  } finally {
    loading.value = false
  }
  await loadGroupKpi()
}

function windowParams() {
  return {
    from: dateRange.value?.[0] ? `${dateRange.value[0]} 00:00:00` : undefined,
    to: dateRange.value?.[1] ? `${dateRange.value[1]} 23:59:59` : undefined
  }
}

async function loadGroupKpi() {
  if (!groupId.value) {
    groupKpi.value = null
    return
  }
  const res = await fetchGroupRuntimeKpi(groupId.value, windowParams())
  if (!res.success) {
    message.error(res.message || '产线可用率查询失败')
    groupKpi.value = null
    return
  }
  groupKpi.value = res.data || null
}

async function loadGroupOptions() {
  const res = await fetchResourceGroupOptions()
  if (res.success) {
    groupOptions.value = res.data?.items || []
  }
}

onMounted(() => {
  loadGroupOptions()
  load()
})
</script>

<style scoped>
.runtime-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.card-gap {
  margin-top: 4px;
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
  min-width: 220px;
}

.filter-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.filter-actions {
  display: flex;
  align-items: flex-end;
}

.window-line {
  margin-top: 10px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.kpi-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 32px;
}

.kpi-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 120px;
}

.kpi-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.kpi-value {
  font-size: 20px;
  font-weight: 600;
}

.kpi-value--warn {
  color: var(--el-color-danger);
}

.muted {
  color: var(--el-text-color-placeholder);
}

.open-downtime {
  color: var(--el-color-danger);
}
</style>