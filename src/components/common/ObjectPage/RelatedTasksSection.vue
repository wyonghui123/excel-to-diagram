<template>
  <div class="op-related-tasks">
    <div class="ort-toolbar">
      <el-select v-model="statusFilter" size="small" clearable placeholder="全部状态" @change="load">
        <el-option label="全部状态" value="" />
        <el-option v-for="s in statusOptions" :key="s.value" :label="s.label" :value="s.value" />
      </el-select>
      <span class="ort-total">共 {{ total }} 条</span>
    </div>

    <el-table
      v-if="items.length || loading"
      :data="items"
      v-loading="loading"
      size="small"
      max-height="400"
      @row-click="openTask"
    >
      <el-table-column prop="code" label="编号" width="140">
        <template #default="{ row }">{{ row.code || row.id }}</template>
      </el-table-column>
      <el-table-column prop="title" label="任务" min-width="200" />
      <el-table-column label="类型" width="100">
        <template #default="{ row }">{{ typeLabel(row.type) }}</template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <span :class="['ort-status', `is-${row.status || 'unknown'}`]">{{ statusLabel(row.status) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="执行人" width="120">
        <template #default="{ row }">{{ row.executor_assignee || '—' }}</template>
      </el-table-column>
      <el-table-column label="截止" width="140">
        <template #default="{ row }">
          <span :class="{ 'ort-overdue': row.overdue }">{{ formatDate(row.due_at) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="来源" width="100">
        <template #default="{ row }">{{ row.is_head ? '本对象' : '子对象' }}</template>
      </el-table-column>
    </el-table>

    <div v-else class="op-empty-state">
      <AppIcon name="clipboard" size="lg" />
      <p>暂无相关任务</p>
    </div>

    <TaskDetailDrawer
      :visible="drawerVisible"
      :task-id="activeTaskId"
      @close="drawerVisible = false"
      @decided="load"
    />
  </div>
</template>

<script setup>
import { onMounted, ref, watch } from 'vue'
import AppIcon from '@/components/ui/AppIcon/AppIcon.vue'
import TaskDetailDrawer from '@/views/TaskCenter/TaskDetailDrawer.vue'
import { apiV2 } from '@/utils/httpClient'

defineOptions({ name: 'RelatedTasksSection' })

const props = defineProps({
  objectType: { type: String, required: true },
  objectId: { type: [String, Number], required: true },
})

const items = ref([])
const total = ref(0)
const loading = ref(false)
const statusFilter = ref('')
const drawerVisible = ref(false)
const activeTaskId = ref('')

const statusOptions = [
  { value: 'pending', label: '待处理' },
  { value: 'in_progress', label: '进行中' },
  { value: 'approval_pending', label: '待审批' },
  { value: 'completed', label: '已完成' },
  { value: 'failed', label: '失败' },
  { value: 'cancelled', label: '已取消' },
]

const STATUS_LABELS = Object.freeze({
  pending: '待处理',
  in_progress: '进行中',
  approval_pending: '待审批',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
  paused: '已暂停',
})

const TYPE_LABELS = Object.freeze({
  approval: '审批',
  corrective: '纠正',
  verification: '验证',
  task: '任务',
})

function statusLabel(value) {
  return STATUS_LABELS[value] || value || '—'
}

function typeLabel(value) {
  return TYPE_LABELS[value] || value || '—'
}

function formatDate(value) {
  if (!value) return '—'
  return String(value).replace('T', ' ').slice(0, 16)
}

async function load() {
  if (!props.objectType || props.objectId === '' || props.objectId === null) return
  loading.value = true
  try {
    const res = await apiV2.get(
      `/bo/${props.objectType}/${props.objectId}/related-tasks`,
      { params: { status: statusFilter.value || undefined } },
    )
    items.value = res?.data?.items || []
    total.value = res?.data?.total || 0
  } catch (e) {
    items.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

function openTask(row) {
  if (!row?.id) return
  activeTaskId.value = String(row.id)
  drawerVisible.value = true
}

onMounted(load)
watch(() => [props.objectType, props.objectId], load)
</script>

<style scoped>
.op-related-tasks { padding: 4px 0; }
.ort-toolbar { display: flex; align-items: center; gap: 12px; margin-bottom: 8px; }
.ort-total { color: var(--color-text-secondary, #6b7280); font-size: 12px; }
.ort-status {
  display: inline-block; padding: 0 8px; border-radius: 10px;
  font-size: 12px; line-height: 20px; background: #f3f4f6; color: #374151;
}
.ort-status.is-completed { background: #ecfdf5; color: #047857; }
.ort-status.is-failed, .ort-status.is-cancelled { background: #fef2f2; color: #b91c1c; }
.ort-status.is-approval_pending, .ort-status.is-pending { background: #fffbeb; color: #b45309; }
.ort-status.is-in_progress { background: #eff6ff; color: #1d4ed8; }
.ort-overdue { color: #dc2626; font-weight: 600; }
</style>
