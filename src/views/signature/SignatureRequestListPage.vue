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
          <el-button type="primary" :loading="loading" @click="applyFilters">
            查询
          </el-button>
          <el-button @click="resetFilters">重置</el-button>
        </div>
      </div>
    </AppCard>

    <AppCard class="card-gap" :title="listLabel">
      <el-table
        v-loading="loading"
        :data="rows"
        border
        stripe
        row-key="id"
        class="signature-table"
        @row-click="openDetail"
      >
        <el-table-column
          v-for="column in visibleColumns"
          :key="column.field"
          :label="column.label"
          :min-width="column.width || 120"
          show-overflow-tooltip
        >
          <template #default="{ row }">
            <el-tag
              v-if="hasOptions(column)"
              :type="optionBadgeType(column.enum_values, row[column.field], column.badge_colors)"
              size="small"
              disable-transitions
            >
              {{ optionLabel(column.enum_values, row[column.field]) }}
            </el-tag>
            <span v-else>{{ formatCell(column, row[column.field]) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="操作" width="240" fixed="right">
          <template #default="{ row }">
            <div @click.stop>
              <SignatureActionBar
                :actions="row.allowed_actions || []"
                :busy-action="busyAction"
                @action="(action) => handleAction(row, action)"
              />
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination
          layout="total, sizes, prev, pager, next"
          :total="total"
          :current-page="page"
          :page-size="pageSize"
          :page-sizes="[20, 50, 100]"
          @current-change="onPageChange"
          @size-change="onPageSizeChange"
        />
      </div>
    </AppCard>
  </PageShell>
</template>

<script setup>
/**
 * 签署请求列表。
 *
 * 单一事实来源：
 *  - 列/筛选/徽标 → ui-meta list.columns
 *  - 场景下拉     → GET /api/v1/signature/scenes
 *  - 行按钮       → 每行 allowed_actions（后端派生）
 * 本页不做任何状态中文名/颜色/动作条件判断。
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
import { useSignatureMeta } from '@/composables/useSignatureMeta'
import { formatCell, hasOptions, optionBadgeType, optionLabel } from './columnUtils'
import SignatureActionBar from './components/SignatureActionBar.vue'

const route = useRoute()
const router = useRouter()
const { success: showSuccess, error: showError } = useMessage()

const { metas, load: loadMeta } = useSignatureMeta(['signature_request'])

const rows = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const loading = ref(false)
const busyAction = ref('')
const scenes = ref([])

const filters = reactive({
  status: [],
  scene: '',
  origin: '',
  q: ''
})

const listBlock = computed(() => metas.signature_request?.list || {})
const columns = computed(() => listBlock.value.columns || [])
const visibleColumns = computed(() =>
  columns.value.filter((column) => !column.hidden_in_list))
const listLabel = computed(() => metas.signature_request?.label || '签署请求')

const statusColumn = computed(() => columnOf('status'))
const originColumn = computed(() => columnOf('origin'))
const statusOptions = computed(() => statusColumn.value?.enum_values || [])
const originOptions = computed(() => originColumn.value?.enum_values || [])

function columnOf(field) {
  return columns.value.find((column) => column.field === field) || null
}

function applyQuery() {
  const query = route.query || {}
  const status = query.status ? String(query.status).split(',').filter(Boolean) : []
  filters.status = status
  filters.scene = query.scene ? String(query.scene) : ''
  filters.origin = query.origin ? String(query.origin) : ''
  filters.q = query.q ? String(query.q) : ''
  page.value = Math.max(Number(query.page) || 1, 1)
}

function syncQuery() {
  const query = {}
  if (filters.status.length) query.status = filters.status.join(',')
  if (filters.scene) query.scene = filters.scene
  if (filters.origin) query.origin = filters.origin
  if (filters.q.trim()) query.q = filters.q.trim()
  if (page.value > 1) query.page = String(page.value)
  router.replace({ query })
}

function buildParams() {
  const params = {
    limit: pageSize.value,
    offset: (page.value - 1) * pageSize.value
  }
  if (filters.status.length) params.status = filters.status.join(',')
  if (filters.scene) params.scene = filters.scene
  if (filters.origin) params.origin = filters.origin
  if (filters.q.trim()) params.q = filters.q.trim()
  return params
}

async function load() {
  loading.value = true
  try {
    const res = await listSignatureRequests(buildParams())
    if (res?.success === false) throw new Error(res.message || '加载失败')
    const data = res?.data || {}
    rows.value = data.items || []
    total.value = data.total || 0
  } catch (error) {
    rows.value = []
    total.value = 0
    showError(error?.message || '加载失败')
  } finally {
    loading.value = false
  }
}

async function loadScenes() {
  try {
    const res = await listSignatureScenes()
    scenes.value = res?.data?.items || []
  } catch {
    scenes.value = []
  }
}

function applyFilters() {
  page.value = 1
  syncQuery()
  load()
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

function onPageChange(nextPage) {
  page.value = nextPage
  syncQuery()
  load()
}

function onPageSizeChange(size) {
  pageSize.value = size
  page.value = 1
  syncQuery()
  load()
}

function openDetail(row) {
  router.push({ name: 'signature-request-detail', params: { id: row.id } })
}

function goCreate() {
  router.push({ name: 'signature-request-create' })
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
    await load()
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

onMounted(async () => {
  applyQuery()
  await Promise.all([loadMeta(), loadScenes()])
  await load()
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
.signature-table {
  cursor: pointer;
}
.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}
</style>