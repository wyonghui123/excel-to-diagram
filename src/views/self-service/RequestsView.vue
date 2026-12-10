<template>
  <PageShell title="我的申请" subtitle="员工自助 · 申请进度与历史">
    <template #title-bar-actions>
      <el-button v-if="catalogReady" type="primary" @click="router.push('/self-service/requests/create')">
        发起申请
      </el-button>
      <el-button @click="router.push('/self-service/profile')">我的信息</el-button>
    </template>

    <div class="filter-bar">
      <el-select v-model="status" placeholder="全部状态" clearable style="width: 160px" @change="reload">
        <el-option v-for="item in STATUS_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <el-button @click="reload">刷新</el-button>
    </div>

    <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" show-icon />

    <el-table v-loading="loading" :data="items" size="small" empty-text="暂无申请">
      <el-table-column prop="request_no" label="申请编号" width="180" />
      <el-table-column prop="title" label="标题" min-width="200" />
      <el-table-column label="状态" width="110">
        <template #default="{ row }">
          <el-tag :type="statusTagType(row.status)" size="small">{{ statusLabel(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="priority" label="优先级" width="100" />
      <el-table-column prop="created_at" label="提交时间" width="180" />
      <el-table-column label="操作" width="100">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row)">详情</el-button>
        </template>
      </el-table-column>
    </el-table>

    <div v-if="hasMore" class="load-more">
      <el-button :loading="loadingMore" @click="loadMore">加载更多</el-button>
    </div>
  </PageShell>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import { selfServiceApi } from '@/utils/api'

const STATUS_OPTIONS = [
  { value: 'submitted', label: '待审批' },
  { value: 'approved', label: '已通过' },
  { value: 'rejected', label: '已驳回' },
  { value: 'completed', label: '已完成' },
  { value: 'cancelled', label: '已撤销' },
  { value: 'closed', label: '已关闭' }
]

const STATUS_LABELS = {
  draft: '草稿',
  submitted: '待审批',
  approved: '已通过',
  rejected: '已驳回',
  completed: '已完成',
  cancelled: '已撤销',
  closed: '已关闭'
}

const router = useRouter()
const items = ref([])
const cursor = ref(null)
const hasMore = ref(false)
const status = ref('')
const loading = ref(false)
const loadingMore = ref(false)
const loadError = ref('')
const catalogReady = ref(false)

function statusLabel(value) {
  return STATUS_LABELS[value] || value || '-'
}

function statusTagType(value) {
  if (value === 'completed' || value === 'approved') return 'success'
  if (value === 'rejected') return 'danger'
  if (value === 'submitted') return 'warning'
  return 'info'
}

function openDetail(row) {
  router.push(`/self-service/requests/${row.id}`)
}

async function fetchPage({ append = false } = {}) {
  if (append) loadingMore.value = true
  else loading.value = true
  loadError.value = ''
  try {
    const params = { limit: 20 }
    if (status.value) params.status = status.value
    if (append && cursor.value) params.cursor = cursor.value
    const result = await selfServiceApi.listRequests(params)
    if (!result.success) {
      loadError.value = result.message || '申请列表加载失败'
      return
    }
    const page = result.data || {}
    const rows = page.items || []
    items.value = append ? [...items.value, ...rows] : rows
    cursor.value = page.next_cursor || null
    hasMore.value = Boolean(page.next_cursor)
  } catch (error) {
    loadError.value = error?.message || '申请列表加载失败'
  } finally {
    loading.value = false
    loadingMore.value = false
  }
}

function reload() {
  cursor.value = null
  fetchPage()
}

function loadMore() {
  fetchPage({ append: true })
}

async function loadCatalog() {
  try {
    const result = await selfServiceApi.listCatalog()
    const catalogItems = result.success ? (result.data?.items || []) : []
    catalogReady.value = catalogItems.length > 0
  } catch {
    catalogReady.value = false
  }
}

onMounted(() => {
  fetchPage()
  loadCatalog()
})
</script>

<style scoped>
.filter-bar {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}
.load-more {
  display: flex;
  justify-content: center;
  margin-top: 12px;
}
</style>