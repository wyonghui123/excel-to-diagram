<template>
  <PageShell title="工程变更" :show-back-button="false">
    <template #title-bar-actions>
      <AppButton
        variant="primary"
        data-test="ec-create"
        @click="goCreate"
      >
        新建变更
      </AppButton>
    </template>

    <div class="ec-list">
      <div class="ec-toolbar">
        <span class="ec-toolbar__label">状态</span>
        <el-select
          v-model="filters.status"
          clearable
          placeholder="全部状态"
          class="ec-toolbar__status"
          data-test="ec-status-filter"
          @change="handleSearch"
        >
          <el-option
            v-for="option in statusOptions"
            :key="option.value"
            :label="option.label"
            :value="option.value"
          />
        </el-select>
        <el-button type="primary" data-test="ec-search" @click="handleSearch">查询</el-button>
        <el-button data-test="ec-reset" @click="handleReset">重置</el-button>
      </div>

      <el-alert
        v-if="error"
        type="error"
        :closable="false"
        show-icon
        class="ec-alert"
        data-test="ec-list-error"
        :title="error"
      />

      <!-- [M2 2026-12-13] 换壳为元数据列表：9 列来自 engineering_change.yaml 的 ui_view_config，
           保留原页面的筛选、错误提示、行点击与 4 个自定义单元格插槽 -->
      <MetaListPage
        ref="listRef"
        class="ec-table"
        data-test="ec-table"
        object-type="engineering_change"
        display-mode="embedded"
        hide-toolbar
        :enable-detail="false"
        :enable-auto-crud="false"
        :row-actions-override="[]"
        :options="{ fetcher, pageSize: 20 }"
        empty-text="暂无工程变更单"
        @row-click="handleRowClick"
      >
        <template #cell-change_no="{ row }">
          <el-link type="primary" data-test="ec-row-no" @click.stop="goDetail(row)">
            {{ row.change_no || '—' }}
          </el-link>
        </template>
        <template #cell-status="{ row }">
          <EnumTag
            enum-name="engineering_change_status"
            :value="row.status"
            data-test="ec-row-status"
          />
        </template>
        <template #cell-item_no="{ row }">
          {{ itemLabel(row) }}
        </template>
        <template #cell-project_no="{ row }">
          {{ projectLabel(row) }}
        </template>
        <!-- 生效日 / 创建时间：元数据把 *_date / *_at 统一按 datetime 格式化，
             本页沿用换壳前「原值直出」的展示口径，故用插槽覆盖 -->
        <template #cell-effective_date="{ row }">
          {{ row.effective_date || '—' }}
        </template>
        <template #cell-created_at="{ row }">
          {{ row.created_at || '—' }}
        </template>
        <template #cell-line_count="{ row }">
          {{ row.line_count ?? 0 }}
        </template>
        <template #cell-is_auto_apply="{ row }">
          <el-tag
            v-if="isAutoApply(row)"
            size="small"
            type="success"
            data-test="ec-row-auto-apply"
          >自动</el-tag>
          <span v-else class="ec-muted">—</span>
          <el-tag
            v-if="isAutoApplyOverdue(row)"
            size="small"
            type="warning"
            class="ec-due-tag"
            data-test="ec-row-auto-apply-due"
          >待应用</el-tag>
        </template>
      </MetaListPage>
    </div>
  </PageShell>
</template>

<script setup>
import { reactive, ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { PageShell, AppButton } from '@/components/common'
import MetaListPage from '@/components/business/MetaListPage/MetaListPage.vue'
import { listChanges } from '@/services/domain/D06/engineeringChangeService'
import { getEnum } from '@/services/meta/metaEnumService'
import EnumTag from '@/components/meta/EnumTag.vue'

defineOptions({ name: 'EngineeringChangeListPage' })

// [B2-3 2026-11-13] 状态枚举由后端 /api/v2/meta/enums/engineering_change_status 下发，
// 前端不再维护 label/color 副本。
const router = useRouter()

const listRef = ref(null)
const filters = reactive({ status: '' })
const statusOptions = ref([])
const error = ref('')

function itemLabel(row) {
  const code = row?.item_no
  const name = row?.item_name
  if (code && name) return `${code} ${name}`
  if (code || name) return code || name
  return row?.item_id ?? '—'
}

function projectLabel(row) {
  const code = row?.project_no
  const name = row?.project_name
  if (code && name) return `${code} ${name}`
  if (code || name) return code || name
  return row?.project_id ?? '—'
}

// P2-1：is_auto_apply 是 0/1 整数（SQLite），仅 approved 且已到生效日才算待应用
function isAutoApply(row) {
  return row?.is_auto_apply === true || row?.is_auto_apply === 1
}

function localToday() {
  const now = new Date()
  const pad = (n) => String(n).padStart(2, '0')
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
}

function isAutoApplyOverdue(row) {
  if (!isAutoApply(row) || row?.status !== 'approved' || !row?.effective_date) return false
  return String(row.effective_date).slice(0, 10) <= localToday()
}

/**
 * 元数据列表取数：沿用 listChanges 契约（{page, page_size, status} → {success, data}）。
 * 失败时页内 alert 已提示，这里回传空页以清空旧数据（与换壳前 rows/total 归零一致）。
 */
async function fetcher(params) {
  const query = { page: params.page, page_size: params.pageSize }
  if (filters.status) query.status = filters.status

  try {
    const result = await listChanges(query)
    if (!result?.success) {
      error.value = result?.message || '工程变更单列表查询失败'
      return { success: true, data: { items: [], total: 0 } }
    }
    error.value = ''
    return result
  } catch (e) {
    error.value = e?.message || '工程变更单列表查询失败'
    return { success: true, data: { items: [], total: 0 } }
  }
}

function reloadFromFirstPage() {
  if (listRef.value?.pagination) listRef.value.pagination.current = 1
  listRef.value?.loadList?.()
}

function handleSearch() {
  reloadFromFirstPage()
}

function handleReset() {
  filters.status = ''
  reloadFromFirstPage()
}

function goCreate() {
  router.push({ name: 'engineering-change-diff' })
}

function goDetail(row) {
  if (!row?.id) return
  router.push({ name: 'engineering-change-detail', params: { id: String(row.id) } })
}

// MetaListPage 的 row-click 载荷是 { row, column, event }，兼容直接传 row 的调用
function handleRowClick(payload) {
  goDetail(payload?.row || payload)
}

async function loadStatusEnum() {
  try {
    const items = await getEnum('engineering_change_status')
    // 状态列渲染交给 EnumTag（label/color 由后端下发），此处只取筛选项
    statusOptions.value = items.map(item => ({ value: item.value, label: item.label }))
  } catch (e) {
    statusOptions.value = []
  }
}

onMounted(() => {
  // 枚举仅用于筛选下拉项，不应阻塞列表首屏（后端旧版本无枚举端点时列表仍可用）
  void loadStatusEnum()
})
</script>

<style scoped lang="scss">
.ec-list {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-sm);
}

.ec-muted {
  color: var(--text-secondary);
}

.ec-due-tag {
  margin-left: 6px;
}

.ec-toolbar {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
  flex-wrap: wrap;
}

.ec-toolbar__label {
  font-size: 13px;
  color: var(--color-text-secondary);
}

.ec-toolbar__status {
  width: 160px;
}

.ec-alert {
  margin: 0;
}

.ec-table {
  width: 100%;
}
</style>