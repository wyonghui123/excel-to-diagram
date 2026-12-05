<template>
  <PageShell :title="pageTitle">
    <AppCard v-if="notFound">
      <el-empty description="签署请求不存在" />
      <div class="empty-actions">
        <el-button @click="backToList">返回列表</el-button>
      </div>
    </AppCard>

    <template v-else>
      <AppCard v-loading="loading">
        <div class="detail-head">
          <div class="detail-head-main">
            <div class="detail-subject">{{ request.subject || request.request_no || '-' }}</div>
            <div class="detail-no">{{ request.request_no }}</div>
          </div>
          <div class="detail-head-side">
            <el-tag
              v-if="statusColumn"
              :type="optionBadgeType(statusColumn.enum_values, request.status, statusColumn.badge_colors)"
              size="small"
              disable-transitions
            >
              {{ optionLabel(statusColumn.enum_values, request.status) }}
            </el-tag>
            <SignatureActionBar
              :actions="allowedActions"
              :busy-action="busyAction"
              @action="handleAction"
            />
            <el-button link @click="backToList">返回列表</el-button>
          </div>
        </div>
      </AppCard>

      <AppCard class="card-gap" title="基本信息">
        <el-tabs v-if="tabs.length" v-model="activeTab">
          <el-tab-pane v-for="tab in tabs" :key="tab.key" :label="tab.label" :name="tab.key">
            <el-descriptions
              v-for="section in sectionsFor(tab)"
              :key="section.key"
              :title="section.label"
              :column="section.columns || 2"
              border
              class="section-gap"
            >
              <el-descriptions-item
                v-for="field in section.fields"
                :key="field"
                :label="labelOf(section, field)"
              >
                <el-tag
                  v-if="optionsOf(section, field).length"
                  :type="optionBadgeType(optionsOf(section, field), request[field])"
                  size="small"
                  disable-transitions
                >
                  {{ optionLabel(optionsOf(section, field), request[field]) }}
                </el-tag>
                <span v-else>{{ formatCell(columnOf(field), request[field]) }}</span>
              </el-descriptions-item>
            </el-descriptions>
          </el-tab-pane>
        </el-tabs>

        <template v-else>
          <el-descriptions
            v-for="section in sections"
            :key="section.key"
            :title="section.label"
            :column="section.columns || 2"
            border
            class="section-gap"
          >
            <el-descriptions-item
              v-for="field in section.fields"
              :key="field"
              :label="labelOf(section, field)"
            >
              <el-tag
                v-if="optionsOf(section, field).length"
                :type="optionBadgeType(optionsOf(section, field), request[field])"
                size="small"
                disable-transitions
              >
                {{ optionLabel(optionsOf(section, field), request[field]) }}
              </el-tag>
              <span v-else>{{ formatCell(columnOf(field), request[field]) }}</span>
            </el-descriptions-item>
          </el-descriptions>
        </template>
      </AppCard>

      <AppCard class="card-gap" :title="subTitle('signature_participant')">
        <SignatureSubTable
          :columns="subColumns('signature_participant')"
          :rows="detail.participants || []"
        />
      </AppCard>

      <AppCard class="card-gap" :title="subTitle('signature_task')">
        <SignatureSubTable
          :columns="subColumns('signature_task')"
          :rows="detail.tasks || []"
        />
      </AppCard>

      <AppCard class="card-gap" :title="subTitle('signature_document')">
        <SignatureSubTable
          :columns="subColumns('signature_document')"
          :rows="detail.documents || []"
          previewable
          signed-downloadable
          @preview="previewDocument"
          @download-signed="downloadSigned"
        />
      </AppCard>

      <AppCard class="card-gap" :title="subTitle('signature_event')">
        <SignatureEventTimeline
          :events="events"
          :columns="subColumns('signature_event')"
        />
      </AppCard>
    </template>
  </PageShell>
</template>

<script setup>
/**
 * 签署请求详情。
 *
 * 单一事实来源：
 *  - 分组/字段标签/枚举 → ui-meta detail.sections
 *  - 子表列            → 各子对象 ui-meta list.columns
 *  - 事件流            → GET .../events（后端事件溯源真源）
 *  - 动作区            → allowed_actions（后端派生）
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage } from '@/composables/useMessage'
import { downloadBlob } from '@/utils/httpClient'
import {
  downloadSignatureDocument,
  downloadSignatureEvidence,
  getSignatureRequest,
  listSignatureEvents,
  runSignatureAction
} from '@/services/domain/D06/signatureService'
import { useSignatureMeta } from '@/composables/useSignatureMeta'
import { formatCell, optionBadgeType, optionLabel } from './columnUtils'
import SignatureActionBar from './components/SignatureActionBar.vue'
import SignatureSubTable from './components/SignatureSubTable.vue'
import SignatureEventTimeline from './components/SignatureEventTimeline.vue'

const SUB_TYPES = [
  'signature_participant',
  'signature_task',
  'signature_document',
  'signature_event'
]

const route = useRoute()
const router = useRouter()
const { success: showSuccess, error: showError } = useMessage()

const { metas, load: loadMeta } = useSignatureMeta(['signature_request', ...SUB_TYPES])

const detail = ref({})
const events = ref([])
const allowedActions = ref([])
const loading = ref(false)
const notFound = ref(false)
const busyAction = ref('')
const activeTab = ref('')

const request = computed(() => detail.value.request || {})
const pageTitle = computed(() => request.value.request_no || '签署请求详情')

const requestList = computed(() => metas.signature_request?.list || {})
const detailBlock = computed(() => metas.signature_request?.detail || {})
const columns = computed(() => requestList.value.columns || [])
const sections = computed(() => detailBlock.value.sections || [])
const tabs = computed(() => detailBlock.value.tabs || [])
const statusColumn = computed(() => columnOf('status'))

function columnOf(field) {
  return columns.value.find((column) => column.field === field) || null
}

function sectionsFor(tab) {
  const keys = tab.section_keys || []
  return sections.value.filter((section) => keys.includes(section.key))
}

function labelOf(section, field) {
  return section.field_labels?.[field] || field
}

function optionsOf(section, field) {
  return section.field_options?.[field] || []
}

function subColumns(objectType) {
  return metas[objectType]?.list?.columns || []
}

function subTitle(objectType) {
  return metas[objectType]?.label || ''
}

function backToList() {
  router.push({ name: 'signature-requests' })
}

async function loadDetail() {
  loading.value = true
  notFound.value = false
  try {
    const res = await getSignatureRequest(route.params.id)
    if (res?.success === false) throw new Error(res.message || '加载失败')
    detail.value = res?.data || {}
    allowedActions.value = detail.value.allowed_actions || []
    if (!activeTab.value && tabs.value.length) {
      activeTab.value = tabs.value[0].key
    }
  } catch (error) {
    notFound.value = true
    showError(error?.message || '加载失败')
  } finally {
    loading.value = false
  }
}

async function loadEvents() {
  try {
    const res = await listSignatureEvents(route.params.id)
    events.value = res?.data?.events || []
  } catch {
    events.value = []
  }
}

async function handleAction(action) {
  if (action.id === 'download_evidence') {
    await downloadEvidence(action)
    return
  }
  busyAction.value = action.id
  try {
    const res = await runSignatureAction(route.params.id, action.id, action.values || {})
    if (res?.success === false) throw new Error(res.message || '操作失败')
    showSuccess(`${action.label}成功`)
    await loadDetail()
    await loadEvents()
  } catch (error) {
    showError(error?.message || `${action.label}失败`)
  } finally {
    busyAction.value = ''
  }
}

async function downloadEvidence(action) {
  try {
    const res = await downloadSignatureEvidence(action.bundle_id)
    if (res?.success === false) throw new Error(res.message || '下载失败')
    const blob = res.data instanceof Blob ? res.data : new Blob([res.data])
    downloadBlob(blob, `evidence-${action.bundle_id}.zip`)
  } catch (error) {
    showError(error?.message || '下载失败')
  }
}

async function previewDocument(row) {
  try {
    const res = await downloadSignatureDocument(row.id)
    if (res?.success === false) throw new Error(res.message || '预览失败')
    const blob = res.data instanceof Blob ? res.data : new Blob([res.data])
    const url = URL.createObjectURL(blob)
    window.open(url, '_blank')
    setTimeout(() => URL.revokeObjectURL(url), 60000)
  } catch (error) {
    showError(error?.message || '预览失败')
  }
}

async function downloadSigned(row) {
  try {
    const res = await downloadSignatureDocument(row.id, 'signed')
    if (res?.success === false) throw new Error(res.message || '下载失败')
    const blob = res.data instanceof Blob ? res.data : new Blob([res.data])
    downloadBlob(blob, row.signed_file_name || row.file_name || `document-${row.id}`)
  } catch (error) {
    showError(error?.message || '下载失败')
  }
}

onMounted(async () => {
  await loadMeta()
  if (tabs.value.length) activeTab.value = tabs.value[0].key
  await Promise.all([loadDetail(), loadEvents()])
})
</script>

<style scoped>
.detail-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}
.detail-subject {
  font-size: 18px;
  font-weight: 600;
}
.detail-no {
  margin-top: 4px;
  color: var(--el-text-color-secondary);
  font-family: var(--el-font-family-mono, monospace);
}
.detail-head-side {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
.card-gap {
  margin-top: 16px;
}
.section-gap {
  margin-top: 12px;
}
.empty-actions {
  display: flex;
  justify-content: center;
  margin-top: 12px;
}
</style>