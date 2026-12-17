<!--
  我的目标（B3 自助）
  依据: docs/specs/spec-hcm-performance-b3-2026-12-15.md §10.2
  · 仅展示本人（owner=当前员工）目标；服务端强制 owner_type/owner_id/source_type
  · 状态变更经 /progress 或 /publish 动作提交，锁定目标仅可更新进度
-->
<template>
  <PageShell title="我的目标" subtitle="员工自助 · 目标与进度">
    <template #title-bar-actions>
      <el-button @click="router.push('/self-service/profile')">我的信息</el-button>
      <el-button type="primary" @click="openCreate">新建目标</el-button>
    </template>

    <AppCard title="目标列表">
      <div class="toolbar">
        <el-select
          v-model="filters.status"
          placeholder="全部状态"
          clearable
          style="width: 160px"
          @change="load"
        >
          <el-option
            v-for="(label, value) in STATUS_LABELS"
            :key="value"
            :label="label"
            :value="value"
          />
        </el-select>
        <el-button :loading="loading" @click="load">刷新</el-button>
      </div>

      <el-skeleton v-if="loading" :rows="5" animated />
      <el-alert
        v-else-if="loadError"
        :title="loadError"
        type="error"
        :closable="false"
        show-icon
      />
      <el-empty
        v-else-if="!items.length"
        description="暂无目标，点击右上角「新建目标」开始"
        :image-size="60"
      />
      <el-table v-else :data="items" size="small" stripe>
        <el-table-column prop="goal_no" label="编号" width="120" />
        <el-table-column label="目标" min-width="220">
          <template #default="{ row }">
            <div class="goal-title">{{ row.title }}</div>
            <div v-if="row.description" class="goal-desc">{{ row.description }}</div>
            <div v-if="row.parent_goal_id" class="goal-desc">
              对齐父目标 #{{ row.parent_goal_id }}
            </div>
          </template>
        </el-table-column>
        <el-table-column label="类型" width="80">
          <template #default="{ row }">
            {{ GOAL_TYPE_LABELS[row.goal_type] || row.goal_type }}
          </template>
        </el-table-column>
        <el-table-column label="周期" width="190">
          <template #default="{ row }">{{ row.period_start }} ~ {{ row.period_end }}</template>
        </el-table-column>
        <el-table-column label="进度" width="190">
          <template #default="{ row }">
            <el-progress :percentage="Number(row.progress_pct || 0)" :stroke-width="10" />
            <div v-if="row.metric_name || row.target_value !== null" class="goal-desc">
              {{ row.metric_name || '指标' }}：{{ formatNumber(row.current_value) }} /
              {{ formatNumber(row.target_value) }}{{ row.unit || '' }}
            </div>
          </template>
        </el-table-column>
        <el-table-column label="权重" width="70">
          <template #default="{ row }">{{ row.weight ?? '-' }}</template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag size="small" :type="statusTagType(row.status)">
              {{ STATUS_LABELS[row.status] || row.status }}
            </el-tag>
            <el-tag v-if="row.is_locked" size="small" type="info" class="ml">已锁定</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="200" fixed="right">
          <template #default="{ row }">
            <el-button
              v-if="row.status === 'DRAFT'"
              link
              type="primary"
              @click="publish(row)"
            >发布</el-button>
            <el-button
              v-if="row.status === 'DRAFT'"
              link
              type="primary"
              @click="openEdit(row)"
            >编辑</el-button>
            <el-button
              v-if="canUpdateProgress(row)"
              link
              type="primary"
              @click="openProgress(row)"
            >更新进度</el-button>
          </template>
        </el-table-column>
      </el-table>
    </AppCard>

    <el-dialog
      v-model="editDialog.visible"
      :title="editDialog.id ? '编辑目标' : '新建目标'"
      width="580px"
    >
      <el-form label-width="96px">
        <el-form-item label="标题" required>
          <el-input v-model="editDialog.form.title" maxlength="200" placeholder="目标标题" />
        </el-form-item>
        <el-form-item label="类型" required>
          <el-select v-model="editDialog.form.goal_type" style="width: 100%">
            <el-option
              v-for="(label, value) in GOAL_TYPE_LABELS"
              :key="value"
              :label="label"
              :value="value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="周期" required>
          <el-date-picker
            v-model="editDialog.form.period_start"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="开始日期"
            style="width: 45%"
          />
          <span class="range-sep">至</span>
          <el-date-picker
            v-model="editDialog.form.period_end"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="结束日期"
            style="width: 45%"
          />
        </el-form-item>
        <el-form-item label="权重">
          <el-input-number
            v-model="editDialog.form.weight"
            :min="0.01"
            :step="0.5"
            :precision="2"
          />
        </el-form-item>
        <el-form-item label="指标名称">
          <el-input v-model="editDialog.form.metric_name" maxlength="100" placeholder="如：营收 / 完成率" />
        </el-form-item>
        <el-form-item label="目标值">
          <el-input-number
            v-model="editDialog.form.target_value"
            :precision="2"
            :controls="false"
            style="width: 130px"
          />
          <el-input
            v-model="editDialog.form.unit"
            placeholder="单位"
            style="width: 90px; margin-left: 8px"
          />
          <el-select
            v-model="editDialog.form.progress_direction"
            style="width: 120px; margin-left: 8px"
          >
            <el-option label="越大越好" value="INCREASE" />
            <el-option label="越小越好" value="DECREASE" />
          </el-select>
        </el-form-item>
        <el-form-item label="可见性">
          <el-select v-model="editDialog.form.visibility" style="width: 100%">
            <el-option
              v-for="(label, value) in VISIBILITY_LABELS"
              :key="value"
              :label="label"
              :value="value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="editDialog.form.description" type="textarea" :rows="3" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="editDialog.saving" @click="saveEdit">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="progressDialog.visible" title="更新进度" width="500px">
      <el-form label-width="90px">
        <el-form-item label="当前进度">
          <el-slider
            v-model="progressDialog.form.progress_pct"
            :min="0"
            :max="100"
            :step="5"
            show-input
          />
        </el-form-item>
        <el-form-item label="当前值">
          <el-input-number
            v-model="progressDialog.form.current_value"
            :precision="2"
            :controls="false"
            style="width: 160px"
          />
          <span v-if="progressDialog.goal?.unit" class="unit">{{ progressDialog.goal.unit }}</span>
        </el-form-item>
        <el-form-item v-if="progressTargets.length" label="状态变更">
          <el-select
            v-model="progressDialog.form.status"
            clearable
            placeholder="保持不变"
            style="width: 200px"
          >
            <el-option
              v-for="opt in progressTargets"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="说明">
          <el-input
            v-model="progressDialog.form.reason"
            type="textarea"
            :rows="2"
            placeholder="状态变更原因（可选）"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="progressDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="progressDialog.saving" @click="saveProgress">
          保存
        </el-button>
      </template>
    </el-dialog>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { selfServiceApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'
import { errorCopy } from '@/utils/errorCopy'

defineOptions({ name: 'MyGoals' })

const GOAL_TYPE_LABELS = {
  STRATEGIC: '战略',
  OPERATIONAL: '运营',
  PERFORMANCE: '绩效',
  DEVELOPMENT: '发展'
}
const STATUS_LABELS = {
  DRAFT: '草稿',
  ACTIVE: '进行中',
  AT_RISK: '有风险',
  ACHIEVED: '已达成',
  CANCELLED: '已取消'
}
const VISIBILITY_LABELS = {
  PRIVATE: '仅自己',
  ORG_TREE: '组织可见',
  COMPANY: '全公司可见'
}
const STATUS_TAG = {
  DRAFT: 'info',
  ACTIVE: 'primary',
  AT_RISK: 'warning',
  ACHIEVED: 'success',
  CANCELLED: 'danger'
}
// 与 goal_service._STATUS_ACTIONS 对齐
const PROGRESS_STATUS_OPTIONS = {
  ACTIVE: [
    { value: 'AT_RISK', label: '标记为有风险' },
    { value: 'ACHIEVED', label: '标记为已达成' }
  ],
  AT_RISK: [
    { value: 'ACTIVE', label: '解除风险' },
    { value: 'ACHIEVED', label: '标记为已达成' }
  ],
  ACHIEVED: [
    { value: 'ACTIVE', label: '重新打开' }
  ]
}

const router = useRouter()
const message = useMessage()

const loading = ref(true)
const loadError = ref('')
const items = ref([])
const filters = reactive({ status: '' })

const editDialog = reactive({ visible: false, id: null, saving: false, form: {} })
const progressDialog = reactive({
  visible: false,
  saving: false,
  goal: null,
  form: { progress_pct: 0, current_value: null, status: '', reason: '' }
})

const progressTargets = computed(
  () => PROGRESS_STATUS_OPTIONS[progressDialog.goal?.status] || []
)

function statusTagType(status) {
  return STATUS_TAG[status] || 'info'
}

function formatNumber(value) {
  if (value === null || value === undefined || value === '') return '-'
  const num = Number(value)
  return Number.isNaN(num) ? value : String(Math.round(num * 100) / 100)
}

function canUpdateProgress(row) {
  return ['ACTIVE', 'AT_RISK', 'ACHIEVED'].includes(row.status)
}

function errorMessage(result, fallback) {
  return errorCopy(result?.businessCode || result?.code, result?.message || fallback)
}

function defaultForm() {
  return {
    title: '',
    goal_type: 'PERFORMANCE',
    period_start: '',
    period_end: '',
    weight: 1,
    metric_name: '',
    target_value: null,
    unit: '',
    progress_direction: 'INCREASE',
    visibility: 'PRIVATE',
    description: ''
  }
}

function openCreate() {
  editDialog.id = null
  editDialog.form = defaultForm()
  editDialog.visible = true
}

function openEdit(row) {
  editDialog.id = row.id
  editDialog.form = {
    ...defaultForm(),
    title: row.title || '',
    goal_type: row.goal_type || 'PERFORMANCE',
    period_start: row.period_start || '',
    period_end: row.period_end || '',
    weight: row.weight !== null && row.weight !== undefined ? Number(row.weight) : 1,
    metric_name: row.metric_name || '',
    target_value:
      row.target_value !== null && row.target_value !== undefined
        ? Number(row.target_value)
        : null,
    unit: row.unit || '',
    progress_direction: row.progress_direction || 'INCREASE',
    visibility: row.visibility || 'PRIVATE',
    description: row.description || ''
  }
  editDialog.visible = true
}

async function saveEdit() {
  const form = editDialog.form
  if (!form.title || !form.title.trim()) {
    message.warning?.('请填写目标标题')
    return
  }
  if (!form.period_start || !form.period_end) {
    message.warning?.('请选择目标周期')
    return
  }
  const payload = {
    title: form.title.trim(),
    goal_type: form.goal_type,
    period_start: form.period_start,
    period_end: form.period_end,
    weight: form.weight,
    metric_name: form.metric_name || null,
    target_value: form.target_value,
    unit: form.unit || null,
    progress_direction: form.progress_direction,
    visibility: form.visibility,
    description: form.description || null
  }
  editDialog.saving = true
  try {
    const result = editDialog.id
      ? await selfServiceApi.updateMyGoal(editDialog.id, payload)
      : await selfServiceApi.createMyGoal(payload)
    if (!result.success) {
      message.error?.(errorMessage(result, '保存失败'))
      return
    }
    message.success?.(editDialog.id ? '目标已更新' : '目标已创建')
    editDialog.visible = false
    await load()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '保存失败'))
  } finally {
    editDialog.saving = false
  }
}

async function publish(row) {
  try {
    const result = await selfServiceApi.publishMyGoal(row.id)
    if (!result.success) {
      message.error?.(errorMessage(result, '发布失败'))
      return
    }
    message.success?.('目标已发布')
    await load()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '发布失败'))
  }
}

function openProgress(row) {
  progressDialog.goal = row
  progressDialog.form = {
    progress_pct: Number(row.progress_pct || 0),
    current_value:
      row.current_value !== null && row.current_value !== undefined
        ? Number(row.current_value)
        : null,
    status: '',
    reason: ''
  }
  progressDialog.visible = true
}

async function saveProgress() {
  const goal = progressDialog.goal
  if (!goal) return
  const form = progressDialog.form
  const payload = { progress_pct: form.progress_pct }
  if (form.current_value !== null && form.current_value !== undefined) {
    payload.current_value = form.current_value
  }
  if (form.status) payload.status = form.status
  if (form.reason) payload.reason = form.reason
  progressDialog.saving = true
  try {
    const result = await selfServiceApi.updateMyGoalProgress(goal.id, payload)
    if (!result.success) {
      message.error?.(errorMessage(result, '进度更新失败'))
      return
    }
    message.success?.('目标进度已更新')
    progressDialog.visible = false
    await load()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '进度更新失败'))
  } finally {
    progressDialog.saving = false
  }
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const params = filters.status ? { status: filters.status } : {}
    const result = await selfServiceApi.listMyGoals(params)
    if (!result.success) {
      loadError.value = errorMessage(result, '目标加载失败')
      return
    }
    items.value = result.data?.items || []
  } catch (error) {
    loadError.value = errorCopy(error?.businessCode, error?.message || '目标加载失败')
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.toolbar {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}
.goal-title {
  font-weight: 600;
}
.goal-desc {
  color: #909399;
  font-size: 12px;
  margin-top: 2px;
}
.ml {
  margin-left: 4px;
}
.range-sep {
  margin: 0 6px;
  color: #909399;
}
.unit {
  margin-left: 8px;
  color: #909399;
}
</style>
