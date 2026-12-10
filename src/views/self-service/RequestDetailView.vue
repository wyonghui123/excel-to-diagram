<template>
  <PageShell title="申请详情" subtitle="员工自助 · 申请进度">
    <template #title-bar-actions>
      <el-button @click="router.push('/self-service/requests')">返回列表</el-button>
      <el-button
        v-if="canCancel"
        type="danger"
        plain
        :loading="cancelling"
        @click="cancel"
      >撤销申请</el-button>
    </template>

    <el-skeleton v-if="loading" :rows="6" animated />
    <el-alert v-else-if="loadError" :title="loadError" type="error" :closable="false" show-icon />
    <div v-else class="detail">
      <AppCard title="申请信息">
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="申请编号">{{ request.request_no || '-' }}</el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag :type="statusTagType(request.status)" size="small">{{ statusLabel(request.status) }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="标题">{{ request.title || '-' }}</el-descriptions-item>
          <el-descriptions-item label="期望完成日">{{ request.need_date || '-' }}</el-descriptions-item>
          <el-descriptions-item label="说明" :span="2">{{ request.description || '-' }}</el-descriptions-item>
        </el-descriptions>
      </AppCard>

      <AppCard title="申请明细">
        <div v-for="line in lines" :key="line.id" class="line-block">
          <div class="line-head">
            <span>{{ line.catalog_name || line.catalog_code || '服务项' }}</span>
            <el-tag size="small" type="info">{{ line.status || '-' }}</el-tag>
          </div>
          <el-table :data="line.details || []" size="small" empty-text="无变更明细">
            <el-table-column prop="target_object" label="对象" width="150" />
            <el-table-column prop="change_action" label="动作" width="90" />
            <el-table-column prop="field_name" label="字段" width="160" />
            <el-table-column prop="current_value" label="当前值" min-width="140" />
            <el-table-column prop="new_value" label="申请值" min-width="140" />
            <el-table-column prop="apply_status" label="应用状态" width="110" />
          </el-table>
        </div>
        <el-empty v-if="!lines.length" description="无申请明细" />
      </AppCard>

      <AppCard title="处理任务">
        <el-table :data="tasks" size="small" empty-text="暂无处理任务">
          <el-table-column prop="id" label="任务" width="90" />
          <el-table-column prop="title" label="标题" />
          <el-table-column prop="status" label="状态" width="110" />
          <el-table-column prop="created_at" label="创建时间" width="180" />
        </el-table>
      </AppCard>

      <AppCard title="证明文书">
        <el-table :data="documents" size="small" empty-text="暂无可下载文书">
          <el-table-column prop="document_no" label="文书编号" width="180" />
          <el-table-column prop="issue_date" label="开具日期" width="130" />
          <el-table-column prop="expiry_date" label="有效期至" width="130" />
          <el-table-column label="操作" width="110">
            <template #default="{ row }">
              <el-button link type="primary" @click="download(row)">下载</el-button>
            </template>
          </el-table-column>
        </el-table>
      </AppCard>
    </div>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { downloadBlob } from '@/utils/httpClient'
import { selfServiceApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'

const STATUS_LABELS = {
  draft: '草稿',
  submitted: '待审批',
  approved: '已通过',
  rejected: '已驳回',
  completed: '已完成',
  cancelled: '已撤销',
  closed: '已关闭'
}

const route = useRoute()
const router = useRouter()
const { success: showSuccess, error: showError } = useMessage()

const loading = ref(true)
const loadError = ref('')
const cancelling = ref(false)
const request = ref({})
const lines = ref([])
const tasks = ref([])
const documents = ref([])

const requestId = computed(() => route.params.id)
const canCancel = computed(() => ['draft', 'submitted'].includes(request.value.status))

function statusLabel(value) {
  return STATUS_LABELS[value] || value || '-'
}

function statusTagType(value) {
  if (value === 'completed' || value === 'approved') return 'success'
  if (value === 'rejected') return 'danger'
  if (value === 'submitted') return 'warning'
  return 'info'
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const result = await selfServiceApi.getRequest(requestId.value)
    if (!result.success) {
      loadError.value = result.message || '申请加载失败'
      return
    }
    const data = result.data || {}
    request.value = data.request || {}
    lines.value = data.lines || []
    tasks.value = data.tasks || []
    documents.value = data.documents || []
  } catch (error) {
    loadError.value = error?.message || '申请加载失败'
  } finally {
    loading.value = false
  }
}

async function cancel() {
  cancelling.value = true
  try {
    const result = await selfServiceApi.cancelRequest(requestId.value)
    if (!result.success) {
      showError(result.message || '撤销失败')
      return
    }
    showSuccess('申请已撤销')
    await load()
  } catch (error) {
    showError(error)
  } finally {
    cancelling.value = false
  }
}

async function download(row) {
  try {
    const result = await selfServiceApi.downloadDocument(requestId.value, row.id)
    if (!result.success || !result.data) {
      showError(result.message || '下载失败')
      return
    }
    downloadBlob(result.data, `${row.document_no || 'document'}.html`)
  } catch (error) {
    showError(error)
  }
}

onMounted(load)
</script>

<style scoped>
.detail {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.line-block + .line-block {
  margin-top: 14px;
}
.line-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  font-weight: 600;
}
</style>