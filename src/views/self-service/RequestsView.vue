<template>
  <PageShell title="我的申请" subtitle="员工自助 · 申请进度与历史">
    <template #title-bar-actions>
      <el-button v-if="catalogReady" type="primary" @click="router.push('/self-service/requests/create')">
        发起申请
      </el-button>
      <el-button @click="router.push('/self-service/profile')">我的信息</el-button>
    </template>

    <div class="filter-bar">
      <!-- 状态筛选项取自 status 列的 enum_values（YAML 为真源） -->
      <el-select v-model="status" placeholder="全部状态" clearable style="width: 160px" @change="reload">
        <el-option v-for="item in statusOptions" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <el-button @click="reload">刷新</el-button>
    </div>

    <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" show-icon />

    <DescriptorTable
      v-loading="loading"
      :columns="columns"
      :data="items"
      empty-text="暂无申请"
      :actions-width="100"
    >
      <template #actions="{ row }">
        <el-button link type="primary" @click="openDetail(row)">详情</el-button>
      </template>
    </DescriptorTable>

    <div v-if="hasMore" class="load-more">
      <el-button :loading="loadingMore" @click="loadMore">加载更多</el-button>
    </div>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import DescriptorTable from '@/components/self-service/DescriptorTable.vue'
import { selfServiceApi } from '@/utils/api'

const router = useRouter()
const items = ref([])
const columns = ref([])
const cursor = ref(null)
const hasMore = ref(false)
const status = ref('')
const loading = ref(false)
const loadingMore = ref(false)
const loadError = ref('')
const catalogReady = ref(false)

const statusOptions = computed(() => {
  const statusColumn = columns.value.find((column) => column.field === 'status')
  return statusColumn?.enum_values || []
})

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
    columns.value = page.list_columns || []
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