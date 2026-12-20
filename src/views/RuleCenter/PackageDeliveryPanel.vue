<template>
  <div class="package-delivery-panel">
    <div v-if="errorText" class="pd-error">{{ errorText }}</div>

    <el-collapse v-model="activeSections">
      <el-collapse-item name="export" title="导出配置包">
        <div class="pd-form-row">
          <el-input v-model="exportForm.package_code" size="small" placeholder="package_code，如 acme.cfg" />
          <el-input v-model="exportForm.publisher" size="small" placeholder="publisher" />
          <el-input v-model="exportForm.version" size="small" placeholder="version，如 1.0.0" />
          <el-input v-model="exportForm.tenant_id" size="small" placeholder="tenant_id" />
        </div>
        <div class="pd-form-row">
          <el-input v-model="exportForm.scope" size="small" placeholder="scope，默认 *" />
          <el-input v-model="exportForm.component_kinds" size="small" placeholder="组件 kind，逗号分隔（留空=全部有行组件）" />
          <el-button size="small" type="primary" :loading="loading" @click="runExport">
            导出
          </el-button>
          <el-button v-if="exportRaw?.zip_base64" size="small" @click="downloadZip">
            下载 zip
          </el-button>
        </div>
        <div v-if="exportSummary" class="pd-summary">
          <div>包：{{ exportSummary.package_code }} @ {{ exportSummary.version }}</div>
          <div>摘要：{{ exportSummary.manifest_sha256 }}</div>
          <div>
            组件：
            <span v-for="item in exportSummary.components" :key="`${item.entity}`" class="pd-tag">
              {{ item.kind }}.{{ item.entity }}={{ item.rows }}
            </span>
          </div>
        </div>
      </el-collapse-item>

      <el-collapse-item name="import" title="导入计划与执行（plan / apply）">
        <div class="pd-form-row">
          <el-input v-model="importForm.tenant_id" size="small" placeholder="tenant_id" />
          <el-input v-model="importForm.env" size="small" placeholder="env，默认 default" />
          <el-input v-model="importForm.previous_version" size="small" placeholder="previous_version（升级时填）" />
        </div>
        <el-input
          v-model="importForm.manifestText"
          type="textarea"
          :rows="6"
          placeholder="manifest JSON"
        />
        <div class="pd-form-row">
          <el-button size="small" :loading="loading" @click="runPlan">生成计划</el-button>
          <el-button
            size="small"
            type="primary"
            :loading="loading"
            :disabled="!canWrite"
            @click="runApply"
          >
            执行导入
          </el-button>
          <span v-if="planSummary?.approval_env" class="pd-hint">
            执行前需环境变量：{{ planSummary.approval_env }}
          </span>
        </div>
        <div v-if="planSummary" class="pd-summary">
          <div>包：{{ planSummary.package_code }} @ {{ planSummary.version }}（前序：{{ planSummary.previous_version || '-' }}）</div>
          <div>动作：{{ planSummary.action || '-' }}；plan_hash：{{ planSummary.plan_hash }}</div>
          <div v-if="planSummary.report_hash">预览报告 hash：{{ planSummary.report_hash }}</div>
          <div v-if="planSummary.requires_stage" class="pd-warning">该包需要 stage 流程，请按审批提示执行。</div>
        </div>
        <div v-if="planSummary" class="pd-preview">
          <div class="pd-preview-header">
            <span class="pd-preview-title">升级预览</span>
            <el-button size="small" @click="downloadPreviewReport">导出预览报告 JSON</el-button>
          </div>
          <div class="pd-summary">
            <span v-for="group in previewGroups" :key="group.entity" class="pd-tag">
              {{ group.entity }}={{ group.total }}（{{ formatDispositionCounts(group.by_disposition) }}）
            </span>
          </div>
          <div class="pd-form-row">
            <el-select v-model="previewFilters.entity" size="small" clearable placeholder="按 entity 筛选">
              <el-option v-for="value in filterOptions.entities" :key="value" :label="value" :value="value" />
            </el-select>
            <el-select v-model="previewFilters.disposition" size="small" clearable placeholder="按处置筛选">
              <el-option v-for="value in filterOptions.dispositions" :key="value" :label="value" :value="value" />
            </el-select>
            <el-select v-model="previewFilters.reviewStatus" size="small" clearable placeholder="按审阅状态筛选">
              <el-option v-for="value in filterOptions.reviewStatuses" :key="value" :label="value" :value="value" />
            </el-select>
            <el-input v-model="previewFilters.keyword" size="small" clearable placeholder="关键字（key/字段）" />
            <span class="pd-hint">共 {{ planSummary.items.length }} 项，命中 {{ filteredPreviewItems.length }} 项</span>
          </div>
          <el-table :data="filteredPreviewItems" size="small" border max-height="320">
            <el-table-column prop="component" label="组件" width="140" />
            <el-table-column prop="entity" label="实体" width="150" />
            <el-table-column label="业务键" min-width="160">
              <template #default="{ row }">{{ previewKeyText(row.key) }}</template>
            </el-table-column>
            <el-table-column prop="predicted_disposition" label="处置" width="110" />
            <el-table-column prop="conflict_priority" label="冲突优先级" width="130" />
            <el-table-column prop="review_status" label="审阅状态" width="100" />
            <el-table-column label="差异字段" min-width="150">
              <template #default="{ row }">
                {{ (row.changed_fields || []).join(', ') || '-' }}
              </template>
            </el-table-column>
            <el-table-column label="需审批" width="80">
              <template #default="{ row }">{{ row.requires_approval ? '是' : '-' }}</template>
            </el-table-column>
            <el-table-column prop="note" label="提示" min-width="110" />
          </el-table>
          <div v-if="!planSummary.items.length" class="pd-hint">无预览项</div>
        </div>
        <pre v-if="applyResultText" class="pd-result">{{ applyResultText }}</pre>
      </el-collapse-item>

      <el-collapse-item name="ledger" title="部署账本">
        <div class="pd-form-row">
          <el-input v-model="ledgerForm.tenant_id" size="small" placeholder="tenant_id" />
          <el-input v-model="ledgerForm.env" size="small" placeholder="env" />
          <el-input v-model="ledgerForm.package_code" size="small" placeholder="package_code" />
          <el-button size="small" type="primary" :loading="loading" @click="loadLedger">
            查询
          </el-button>
        </div>
        <el-table v-loading="loading" :data="deployments" size="small" border>
          <el-table-column prop="id" label="ID" width="70" />
          <el-table-column prop="package_code" label="包" min-width="150" />
          <el-table-column prop="version" label="版本" width="90" />
          <el-table-column prop="env" label="环境" width="90" />
          <el-table-column prop="tenant_id" label="租户" width="80" />
          <el-table-column prop="status" label="状态" width="90" />
          <el-table-column prop="plan_hash" label="plan_hash" min-width="140" />
          <el-table-column prop="updated_at" label="更新时间" min-width="150" />
          <el-table-column label="操作" width="80">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="loadDetail(row.id)">
                详情
              </el-button>
            </template>
          </el-table-column>
        </el-table>
        <div v-if="detailSummary" class="pd-summary">
          <div>账本 #{{ detailSummary.id }}：{{ detailSummary.package_code }} @ {{ detailSummary.version }}（{{ detailSummary.env }} / 租户 {{ detailSummary.tenant_id }}）</div>
          <div>状态：{{ detailSummary.status }}；plan_hash：{{ detailSummary.plan_hash }}</div>
          <div>操作人：{{ detailSummary.operator || '-' }}；审批：{{ detailSummary.approval || '-' }}</div>
          <el-table :data="detailSummary.components" size="small" border>
            <el-table-column prop="component" label="组件" width="150" />
            <el-table-column prop="result" label="结果" width="100" />
            <el-table-column prop="rows" label="行数" width="80" />
            <el-table-column prop="code" label="错误码" min-width="160" />
            <el-table-column prop="message" label="错误信息" min-width="200" />
          </el-table>
        </div>
      </el-collapse-item>
    </el-collapse>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useMessage } from '@/composables/useMessage'
import {
  applyRulePackage,
  exportRulePackage,
  getRulePackageDeployment,
  listRulePackageDeployments,
  planRulePackage,
} from '@/services/domain/X1/ruleCenterService'
import {
  buildPreviewReport,
  extractResponseError,
  filterPreviewItems,
  formatJson,
  groupPreviewItems,
  parseComponentKinds,
  parseJsonObject,
  previewFilterOptions,
  previewKeyText,
  previewReportFileName,
  summarizeDeploymentDetail,
  summarizeExportResult,
  summarizePlanResult,
} from '@/views/RuleCenter/packageDelivery'

defineProps({
  canWrite: { type: Boolean, default: false },
})

const { success } = useMessage()
const activeSections = ref(['export'])
const loading = ref(false)
const errorText = ref('')

const exportForm = ref({
  package_code: '',
  publisher: '',
  version: '',
  tenant_id: '',
  scope: '',
  component_kinds: '',
})
const exportRaw = ref(null)
const exportSummary = ref(null)

const importForm = ref({
  tenant_id: '',
  env: '',
  previous_version: '',
  manifestText: '',
})
const planRaw = ref(null)
const planSummary = ref(null)
const previewFilters = ref({
  entity: '',
  disposition: '',
  reviewStatus: '',
  keyword: '',
})
const applyResultText = ref('')

const ledgerForm = ref({ tenant_id: '', env: '', package_code: '' })
const deployments = ref([])
const detailSummary = ref(null)

const filterOptions = computed(() =>
  previewFilterOptions(planSummary.value?.items || []),
)
const previewGroups = computed(() =>
  groupPreviewItems(planSummary.value?.items || []),
)
const filteredPreviewItems = computed(() =>
  filterPreviewItems(planSummary.value?.items || [], previewFilters.value),
)

function formatDispositionCounts(counts) {
  return Object.entries(counts || {})
    .map(([key, value]) => `${key}:${value}`)
    .join(' ')
}

function resetError() {
  errorText.value = ''
}

function responseError(response, fallback) {
  return extractResponseError(response, fallback)
}

async function runExport() {
  resetError()
  const tenantId = Number(exportForm.value.tenant_id)
  if (!exportForm.value.package_code || !exportForm.value.publisher ||
      !exportForm.value.version || !Number.isInteger(tenantId)) {
    errorText.value = 'package_code / publisher / version / tenant_id 必填'
    return
  }
  loading.value = true
  try {
    const payload = {
      package_code: exportForm.value.package_code.trim(),
      publisher: exportForm.value.publisher.trim(),
      version: exportForm.value.version.trim(),
      tenant_id: tenantId,
      scope: exportForm.value.scope.trim() || '*',
      component_kinds: parseComponentKinds(exportForm.value.component_kinds),
    }
    const response = await exportRulePackage(payload)
    const error = responseError(response, '导出包失败')
    if (error) {
      errorText.value = error
      return
    }
    exportRaw.value = response.data || {}
    exportSummary.value = summarizeExportResult(exportRaw.value)
  } catch (err) {
    errorText.value = err?.message || '导出包失败'
  } finally {
    loading.value = false
  }
}

function downloadZip() {
  const base64 = exportRaw.value?.zip_base64
  if (!base64) return
  const binary = window.atob(base64)
  const bytes = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index)
  }
  const blob = new Blob([bytes], { type: 'application/zip' })
  downloadBlob(blob, `${exportForm.value.package_code || 'package'}-${exportForm.value.version || '0'}.zip`)
}

function downloadBlob(blob, fileName) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = fileName
  anchor.click()
  URL.revokeObjectURL(url)
}

function downloadPreviewReport() {
  if (!planRaw.value) return
  const report = buildPreviewReport(planRaw.value)
  const blob = new Blob(
    [JSON.stringify(report, null, 2)],
    { type: 'application/json' },
  )
  downloadBlob(blob, previewReportFileName(report))
}

function buildImportPayload() {
  const tenantId = Number(importForm.value.tenant_id)
  if (!Number.isInteger(tenantId)) {
    throw new Error('tenant_id 必填且为整数')
  }
  const manifest = parseJsonObject(importForm.value.manifestText, 'manifest')
  const payload = {
    manifest,
    tenant_id: tenantId,
    env: importForm.value.env.trim() || 'default',
  }
  if (importForm.value.previous_version.trim()) {
    payload.previous_version = importForm.value.previous_version.trim()
  }
  return payload
}

async function runPlan() {
  resetError()
  let payload
  try {
    payload = buildImportPayload()
  } catch (err) {
    errorText.value = err.message
    return
  }
  loading.value = true
  try {
    const response = await planRulePackage(payload)
    const error = responseError(response, '生成包导入计划失败')
    if (error) {
      errorText.value = error
      planRaw.value = null
      planSummary.value = null
      return
    }
    planRaw.value = response.data || {}
    planSummary.value = summarizePlanResult(planRaw.value)
    previewFilters.value = { entity: '', disposition: '', reviewStatus: '', keyword: '' }
  } catch (err) {
    errorText.value = err?.message || '生成包导入计划失败'
    planRaw.value = null
    planSummary.value = null
  } finally {
    loading.value = false
  }
}

async function runApply() {
  resetError()
  let payload
  try {
    payload = buildImportPayload()
  } catch (err) {
    errorText.value = err.message
    return
  }
  loading.value = true
  try {
    const response = await applyRulePackage(payload)
    const error = responseError(response, '执行包导入失败')
    if (error) {
      errorText.value = error
      return
    }
    const data = response.data || {}
    applyResultText.value = formatJson({
      applied: data.applied,
      write_count: data.write_count,
      ledger: data.ledger
        ? { id: data.ledger.id, status: data.ledger.status, plan_hash: data.ledger.plan_hash }
        : null,
      component_results: data.component_results || [],
    })
    success('包导入 apply 完成')
    await loadLedger()
  } catch (err) {
    errorText.value = err?.message || '执行包导入失败'
  } finally {
    loading.value = false
  }
}

async function loadLedger() {
  resetError()
  loading.value = true
  try {
    const params = {}
    const tenantId = Number(ledgerForm.value.tenant_id)
    if (Number.isInteger(tenantId)) params.tenant_id = tenantId
    if (ledgerForm.value.env.trim()) params.env = ledgerForm.value.env.trim()
    if (ledgerForm.value.package_code.trim()) {
      params.package_code = ledgerForm.value.package_code.trim()
    }
    const response = await listRulePackageDeployments(params)
    const error = responseError(response, '查询包部署账本失败')
    if (error) {
      errorText.value = error
      return
    }
    deployments.value = response.data?.items || []
  } catch (err) {
    errorText.value = err?.message || '查询包部署账本失败'
  } finally {
    loading.value = false
  }
}

async function loadDetail(deploymentId) {
  resetError()
  loading.value = true
  try {
    const response = await getRulePackageDeployment(deploymentId)
    const error = responseError(response, '查询账本详情失败')
    if (error) {
      errorText.value = error
      detailSummary.value = null
      return
    }
    detailSummary.value = summarizeDeploymentDetail(response.data || {})
  } catch (err) {
    errorText.value = err?.message || '查询账本详情失败'
    detailSummary.value = null
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.package-delivery-panel {
  padding: 4px 0;
}
.pd-error {
  color: #f56c6c;
  margin-bottom: 8px;
}
.pd-warning {
  color: #e6a23c;
}
.pd-form-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
  align-items: center;
}
.pd-form-row .el-input,
.pd-form-row .el-select {
  width: 200px;
}
.pd-summary {
  margin-top: 8px;
  font-size: 13px;
  line-height: 1.7;
}
.pd-tag {
  display: inline-block;
  margin-right: 8px;
  padding: 0 6px;
  background: #f4f4f5;
  border-radius: 3px;
}
.pd-hint {
  font-size: 12px;
  color: #909399;
}
.pd-preview {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid #ebeef5;
}
.pd-preview-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}
.pd-preview-title {
  font-weight: 600;
  font-size: 13px;
}
.pd-result {
  margin-top: 8px;
  padding: 8px;
  max-height: 260px;
  overflow: auto;
  background: #f7f7f7;
  font-size: 12px;
}
</style>
