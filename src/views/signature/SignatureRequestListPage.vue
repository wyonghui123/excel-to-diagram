<template>
  <PageShell title="电子签署">
    <template #title-bar-actions>
      <el-button type="primary" size="small" @click="goCreate">新建签署</el-button>
    </template>
    <AppCard title="筛选">
      <div class="filter-grid">
        <label v-if="statusColumn" class="filter-item">
          <span class="filter-label">{{ statusColumn.label }}</span>
          <el-select
            v-model="filters.status"
            multiple
            collapse-tags
            clearable
            placeholder="全部"
          >
            <el-option
              v-for="option in statusOptions"
              :key="option.value"
              :label="option.label"
              :value="option.value"
            />
          </el-select>
        </label>

        <label class="filter-item">
          <span class="filter-label">场景</span>
          <el-select v-model="filters.scene" clearable placeholder="全部">
            <el-option
              v-for="scene in scenes"
              :key="scene.code"
              :label="scene.name"
              :value="scene.code"
            />
          </el-select>
        </label>

        <label v-if="originColumn" class="filter-item">
          <span class="filter-label">{{ originColumn.label }}</span>
          <el-select v-model="filters.origin" clearable placeholder="全部">
            <el-option
              v-for="option in originOptions"
              :key="option.value"
              :label="option.label"
              :value="option.value"
            />
          </el-select>
        </label>

        <label class="filter-item filter-item--wide">
          <span class="filter-label">关键字</span>
          <el-input
            v-model="filters.q"
            clearable
            placeholder="签署编号 / 主题"
            @input="onKeywordInput"
            @keyup.enter="applyFilters"
          />
        </label>

        <div class="filter-actions">
          <el-button type="primary" data-test="sig-search" :loading="loading" @click="applyFilters">
            查询
          </el-button>
          <el-button data-test="sig-reset" @click="resetFilters">重置</el-button>
        </div>
      </div>
    </AppCard>

    <AppCard class="card-gap" :title="listLabel">
      <MetaListPage
        ref="listRef"
        data-test="signature-table"
        object-type="signature_request"
        display-mode="embedded"
        hide-toolbar
        :enable-detail="false"
        :enable-auto-crud="false"
        :row-actions-override="[]"
        :extra-columns="extraColumns"
        :options="listOptions"
        empty-text="暂无签署请求"
        @row-click="openDetail"
      >
        <!-- 时间列保留原展示口径（MetaListPage 默认会把 _at 列格式化为中文日期） -->
        <template #cell-created_at="{ row, column }">
          {{ formatCell(column, row.created_at) }}
        </template>
        <template #cell-completed_at="{ row, column }">
          {{ formatCell(column, row.completed_at) }}
        </template>
        <!-- 行内动作列：按钮由后端下发的 allowed_actions 决定，不做前端条件判断 -->
        <template #cell-__actions="{ row }">
          <div @click.stop>
            <SignatureActionBar
              :actions="row.allowed_actions || []"
              :busy-action="busyAction"
              @action="(action) => handleAction(row, action)"
            />
          </div>
        </template>
      </MetaListPage>
    </AppCard>
  </PageShell>
</template>

<script setup>
/**
 * 签署请求列表。
 *
 * 单一事实来源：
 *  - 列/徽标/筛选选项 → ui-meta list.columns（经 MetaListPage 渲染）
 *  - 场景下拉         → GET /api/v1/signature/scenes
 *  - 行按钮           → 每行 allowed_actions（后端派生）
 * 本页不做任何状态中文名/颜色/动作条件判断。
 *
 * [2026-12-13 换壳] 表格/分页/空态改用通用 MetaListPage：
 *  - 行内动作列通过 extraColumns + #cell-__actions 插槽保留（不退化成功下拉菜单）；
 *  - 分页仍是 {limit, offset} 语义，在 fetcher 内换算成 MetaListPage 的 {page, pageSize}；
 *  - URL query（status/scene/origin/q/page）在 fetcher 内回写，保持链接可分享。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage } from '@/composables/useMessage'
import { downloadBlob } from '@/utils/httpClient'
import {
  downloadSignatureEvidence,
  listSignatureRequests,
  listSignatureScenes,
  runSignatureAction
} from '@/services/domain/D06/signatureService'
import MetaListPage from '@/components/business/MetaListPage/MetaListPage.vue'
import { formatCell } from './columnUtils'
import SignatureActionBar from './components/SignatureActionBar.vue'

const route = useRoute()
const router = useRouter()
const { success: showSuccess, error: showError } = useMessage()

const listRef = ref(null)
const busyAction = ref('')
const scenes = ref([])

// 纯 UI 追加列：行内动作列宽度/固定右侧，与原页面完全一致
const extraColumns = [{ prop: '__actions', label: '操作', width: 240, fixed: 'right' }]

const filters = reactive({
  status: [],
  scene: '',
  origin: '',
  q: ''
})

// 列/标签直接取 MetaListPage 已加载的 ui-meta，避免二次请求
const listMeta = computed(() => listRef.value?.metaConfig || {})
const columns = computed(() => listMeta.value.list?.columns || [])
const listLabel = computed(() => listMeta.value.label || '签署请求')
const loading = computed(() => listRef.value?.loading || false)

const statusColumn = computed(() => columnOf('status'))
const originColumn = computed(() => columnOf('origin'))
const statusOptions = computed(() => statusColumn.value?.enum_values || [])
const originOptions = computed(() => originColumn.value?.enum_values || [])

function columnOf(field) {
  return columns.value.find((column) => (column.key || column.field) === field) || null
}

// 深链带入的页码：仅用于首次加载，之后由 MetaListPage 分页器驱动
let initialPage = 1
let firstFetch = true

function applyQuery() {
  const query = route.query || {}
  const status = query.status ? String(query.status).split(',').filter(Boolean) : []
  filters.status = status
  filters.scene = query.scene ? String(query.scene) : ''
  filters.origin = query.origin ? String(query.origin) : ''
  filters.q = query.q ? String(query.q) : ''
  initialPage = Math.max(Number(query.page) || 1, 1)
}

function buildQuery(currentPage) {
  const query = {}
  if (filters.status.length) query.status = filters.status.join(',')
  if (filters.scene) query.scene = filters.scene
  if (filters.origin) query.origin = filters.origin
  if (filters.q.trim()) query.q = filters.q.trim()
  if (currentPage > 1) query.page = String(currentPage)
  return query
}

function syncQuery(currentPage) {
  const next = buildQuery(currentPage)
  const same = ['status', 'scene', 'origin', 'q', 'page']
    .every((key) => String(route.query[key] || '') === String(next[key] || ''))
  if (!same) router.replace({ query: next })
}

async function fetcher({ page, pageSize }) {
  // 首次加载沿用 URL 页码（深链刷新/分享链接），避免多打一次请求
  const current = firstFetch ? initialPage : page
  firstFetch = false
  if (current !== page && listRef.value) {
    listRef.value.pagination.current = current
  }
  syncQuery(current)

  const params = {
    limit: pageSize,
    offset: (current - 1) * pageSize
  }
  if (filters.status.length) params.status = filters.status.join(',')
  if (filters.scene) params.scene = filters.scene
  if (filters.origin) params.origin = filters.origin
  if (filters.q.trim()) params.q = filters.q.trim()

  try {
    const res = await listSignatureRequests(params)
    if (res?.success === false) throw new Error(res.message || '加载失败')
    return { success: true, data: res?.data || { items: [], total: 0 } }
  } catch (error) {
    showError(error?.message || '加载失败')
    // 返回空页而不是 success:false，避免 MetaListPage 再弹一次全局错误
    return { success: true, data: { items: [], total: 0 } }
  }
}

const listOptions = { fetcher, pageSize: 20, pageSizes: [20, 50, 100] }

function applyFilters() {
  const list = listRef.value
  if (!list) return
  list.pagination.current = 1
  list.loadList()
}

function resetFilters() {
  filters.status = []
  filters.scene = ''
  filters.origin = ''
  filters.q = ''
  applyFilters()
}

let keywordTimer = null
function onKeywordInput() {
  if (keywordTimer) clearTimeout(keywordTimer)
  keywordTimer = setTimeout(applyFilters, 300)
}

function openDetail(payload) {
  const row = payload?.row || payload
  if (!row?.id) return
  router.push({ name: 'signature-request-detail', params: { id: row.id } })
}

function goCreate() {
  router.push({ name: 'signature-request-create' })
}

async function loadScenes() {
  try {
    const res = await listSignatureScenes()
    scenes.value = res?.data?.items || []
  } catch {
    scenes.value = []
  }
}

async function handleAction(row, action) {
  if (action.id === 'download_evidence') {
    await downloadEvidence(action)
    return
  }
  busyAction.value = action.id
  try {
    const res = await runSignatureAction(row.id, action.id, action.values || {})
    if (res?.success === false) throw new Error(res.message || '操作失败')
    showSuccess(`${action.label}成功`)
    await listRef.value?.loadList()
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

// 筛选条件必须在 MetaListPage 首次 fetch 之前从 URL 还原
applyQuery()

onMounted(async () => {
  await loadScenes()
})
</script>

<style scoped>
.filter-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px 16px;
  align-items: end;
}
.filter-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.filter-item--wide {
  grid-column: span 2;
}
.filter-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.filter-actions {
  display: flex;
  gap: 8px;
  align-items: center;
}
.card-gap {
  margin-top: 16px;
}
</style>