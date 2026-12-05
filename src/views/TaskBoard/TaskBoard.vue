<template>
  <div class="task-board">
    <SubNavTabs :tabs="tabs" :model-value="activeTab" aria-label="作业任务看板" @update:model-value="onTab" />

    <div class="tb-toolbar">
      <select v-model="statusFilter" class="tb-select" aria-label="状态筛选" @change="reload">
        <option value="">全部状态</option>
        <option v-for="(label, code) in statusOptions" :key="code" :value="code">{{ label }}</option>
      </select>
      <span v-if="total > 0" class="tb-total">共 {{ total }} 条</span>
    </div>

    <div class="tb-content">
      <div v-if="loading" data-test="loading" class="tb-state">加载中…</div>
      <div v-else-if="error" data-test="error" class="tb-state tb-error">{{ error }}</div>
      <table v-else class="tb-table">
        <thead>
          <tr>
            <th>任务</th>
            <th>动作</th>
            <th>源位 → 目标位</th>
            <th>物料</th>
            <th>计划数量</th>
            <th>HU / 批次</th>
            <th>状态</th>
            <th>波次 / 派工包</th>
            <th>到期</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.task_id" data-test="board-row" @click="openDetail(row.task_id)">
            <td>{{ row.code || row.task_id }}</td>
            <td>{{ taskKindLabel(row.task_kind) }}</td>
            <td>
              <template v-if="isMoveKind(row.task_kind)">
                {{ row.from_location_code || '—' }} → {{ row.to_location_code || '—' }}
              </template>
              <template v-else>—</template>
            </td>
            <td>{{ row.item_code ? `${row.item_code}${row.item_name ? ' ' + row.item_name : ''}` : '—' }}</td>
            <td>
              <template v-if="isMoveKind(row.task_kind)">{{ row.qty_planned ?? '—' }}</template>
              <template v-else>—</template>
            </td>
            <td>
              <template v-if="isMoveKind(row.task_kind)">
                {{ row.hu_no || '—' }} / {{ row.batch_no || '—' }}
              </template>
              <template v-else>—</template>
            </td>
            <td>{{ statusLabel(row) }}</td>
            <td>{{ [row.wave_no, row.group_no].filter(Boolean).join(' / ') || '—' }}</td>
            <td>{{ row.due_at || '—' }}</td>
          </tr>
        </tbody>
      </table>
      <div v-if="!loading && !error && !rows.length" data-test="empty" class="tb-state">暂无作业任务</div>
    </div>

    <TaskDetailDrawer
      :visible="drawerVisible"
      :task-id="drawerTaskId"
      :current-actor="currentActor"
      @close="drawerVisible = false"
      @claimed="reload"
      @decided="reload"
    />
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { SubNavTabs } from '@/components/common'
import TaskDetailDrawer from '@/components/task/TaskDetailDrawer.vue'
import { fetchTaskBoard, normalizeBoardResponse } from '@/services/domain/X1/taskBoardService'
import { TASK_KIND_LABELS, BOARD_TAB_KINDS, taskKindLabel, isMoveKind } from '@/constants/taskKind'
import { statusLabel } from '@/constants/taskStatus'
import { TASK_STATUS_LABELS } from '@/constants/taskStatus'
import { useAuthStore } from '@/stores/authStore'

defineOptions({ name: 'TaskBoard' })

const tabs = [
  { key: '', label: '全部' },
  ...BOARD_TAB_KINDS.map(kind => ({ key: kind, label: TASK_KIND_LABELS[kind] || kind }))
]
const statusOptions = TASK_STATUS_LABELS

const activeTab = ref('')
const statusFilter = ref('')
const rows = ref([])
const total = ref(0)
const loading = ref(false)
const error = ref('')
const drawerVisible = ref(false)
const drawerTaskId = ref('')

const authStore = useAuthStore()
const currentActor = ref(authStore.user?.user_id || authStore.user?.username || '')

function onTab(key) {
  activeTab.value = key
  reload()
}

async function reload() {
  loading.value = true
  error.value = ''
  try {
    const res = await fetchTaskBoard({
      taskKind: activeTab.value || undefined,
      status: statusFilter.value || undefined,
      page: 1,
      pageSize: 100
    })
    const data = normalizeBoardResponse(res)
    rows.value = data.items
    total.value = data.total
  } catch (e) {
    error.value = e?.message || String(e)
    rows.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

function openDetail(taskId) {
  drawerTaskId.value = taskId
  drawerVisible.value = true
}

onMounted(reload)
</script>

<style scoped>
.task-board { flex: 1; display: flex; flex-direction: column; min-height: 0; }
.tb-toolbar { display: flex; align-items: center; gap: 8px; padding: 8px var(--spacing-md); }
.tb-select { padding: 4px 8px; border: 1px solid var(--color-border); border-radius: 4px; background: #fff; }
.tb-total { color: var(--color-text-secondary); font-size: 13px; }
.tb-content { flex: 1; overflow: auto; padding: 0 var(--spacing-md) var(--spacing-md); }
.tb-table { width: 100%; border-collapse: collapse; }
.tb-table th, .tb-table td { text-align: left; padding: 8px; border-bottom: 1px solid var(--color-border); white-space: nowrap; }
.tb-table tbody tr { cursor: pointer; }
.tb-table tbody tr:hover { background: var(--color-bg-layout); }
.tb-state { padding: 24px; text-align: center; color: var(--color-text-secondary); }
.tb-error { color: #f56c6c; }
@media screen and (max-width: 768px) {
  .tb-table { min-width: 760px; }
}
</style>
