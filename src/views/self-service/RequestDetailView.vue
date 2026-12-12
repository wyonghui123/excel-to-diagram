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
        <DescriptorFacets
          :facets="detailFacets"
          :data="request"
          :show-labels="detailFacets.length > 1"
        />
      </AppCard>

      <AppCard title="申请明细">
        <div v-for="line in lines" :key="line.id" class="line-block">
          <DescriptorFacets :facets="lineFacets" :data="line" :columns="3" :show-labels="false" />
          <DescriptorTable
            :columns="changeColumns"
            :data="line.details || []"
            empty-text="无变更明细"
          >
            <!-- 当前值为端点按目标对象实时求值，不属于变更行字段：与申请值同格并列展示 -->
            <template #cell-new_value="{ row, column }">
              <span>{{ formatCell(row, column) }}</span>
              <span class="current-value">当前：{{ formatCell(row, { field: 'current_value' }) }}</span>
            </template>
          </DescriptorTable>
        </div>
        <el-empty v-if="!lines.length" description="无申请明细" />
      </AppCard>

      <AppCard title="处理任务">
        <DescriptorTable :columns="taskColumns" :data="tasks" empty-text="暂无处理任务" :actions-visible="false" />
      </AppCard>

      <AppCard title="证明文书">
        <DescriptorTable :columns="documentColumns" :data="documents" empty-text="暂无可下载文书">
          <template #actions="{ row }">
            <el-button link type="primary" @click="download(row)">下载</el-button>
          </template>
        </DescriptorTable>
      </AppCard>
    </div>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import DescriptorFacets from '@/components/self-service/DescriptorFacets.vue'
import DescriptorTable from '@/components/self-service/DescriptorTable.vue'
import { downloadBlob } from '@/utils/httpClient'
import { selfServiceApi } from '@/utils/api'
import { formatCell } from '@/utils/viewDescriptor'
import { useMessage } from '@/composables/useMessage'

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
const detailFacets = ref([])
const lineColumns = ref([])
const changeColumns = ref([])
const taskColumns = ref([])
const documentColumns = ref([])

const requestId = computed(() => route.params.id)
const canCancel = computed(() => ['draft', 'submitted'].includes(request.value.status))
// 行字段复用列描述：字段面与列表列同源（YAML ui_view_config.list.columns）
const lineFacets = computed(() => (
  lineColumns.value.length
    ? [{ key: 'line', label: '', fields: lineColumns.value }]
    : []
))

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
    detailFacets.value = data.detail_facets || []
    lineColumns.value = data.line_columns || []
    changeColumns.value = data.change_columns || []
    taskColumns.value = data.task_columns || []
    documentColumns.value = data.document_columns || []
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
  margin-top: 16px;
}
.current-value {
  margin-left: 6px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
</style>