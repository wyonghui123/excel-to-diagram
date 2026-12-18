<!--
  费用预算管理（财务费控 P1 · T14）
  依据: docs/specs/spec-finance-expense-control-2026-12-18.md §6.11 / §9.2
  · 预算仅定义（范围/期间/币种/额度/阈值）；已用/占用/可用由 GET /expenses/budgets/{id}/usage 动态派生，前端不落库
  · 新建/编辑预算、关闭生效中预算、删除草稿预算
-->
<template>
  <PageShell title="费用预算" subtitle="财务费控 · 预算定义与实时用量（动态派生）">
    <template #title-bar-actions>
      <el-button :loading="loading" data-testid="btn-refresh" @click="loadAll">刷新</el-button>
      <el-button type="primary" data-testid="btn-new-budget"
                 :data-permission="ACTION_PERMS['expense_budget.create']"
                 @click="openDialog()">
        {{ createActionLabel }}
      </el-button>
    </template>

    <AppCard>
      <el-skeleton v-if="loading && !budgets.length" :rows="4" animated />
      <el-empty v-else-if="!budgets.length" description="暂无费用预算" />
      <el-table v-else :data="budgets" size="small" stripe>
        <el-table-column v-for="col in LIST_COLUMNS" :key="col.field"
                         :prop="col.field" :label="fieldLabel(col.field)"
                         :width="col.width || 120">
          <template #default="{ row }">
            <span v-if="col.field === 'budget_type'">
              {{ enumLabel('budget_type', row.budget_type) }}
            </span>
            <span v-else-if="col.field === 'budget_amount'">
              {{ fmtMoney(row.budget_amount) }}
            </span>
            <el-tag v-else-if="col.field === 'status'" size="small"
                    :type="statusTag(row.status)">
              {{ enumLabel('status', row.status) }}
            </el-tag>
            <span v-else>{{ row[col.field] }}</span>
          </template>
        </el-table-column>
        <el-table-column label="已用" width="110">
          <template #default="{ row }">
            <span data-testid="usage-used">{{ fmtMoney(usageOf(row).used_amount) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="占用" width="110">
          <template #default="{ row }">{{ fmtMoney(usageOf(row).reserved_amount) }}</template>
        </el-table-column>
        <el-table-column label="可用" width="110">
          <template #default="{ row }">
            <span data-testid="usage-available">{{ fmtMoney(usageOf(row).available_amount) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="200" fixed="right">
          <template #default="{ row }">
            <el-button v-if="isActionVisible(actionById('edit'), row)" link type="primary"
                       data-testid="btn-edit-budget"
                       :data-permission="ACTION_PERMS['expense_budget.update']"
                       @click="openDialog(row)">{{ actionLabel('edit') }}</el-button>
            <el-button v-if="isActionVisible(actionById('activate'), row)" link type="primary"
                       data-testid="btn-activate-budget"
                       :data-permission="ACTION_PERMS['expense_budget.activate']"
                       @click="activateBudget(row)">{{ actionLabel('activate') }}</el-button>
            <el-button v-if="isActionVisible(actionById('close'), row)" link type="warning"
                       data-testid="btn-close-budget"
                       :data-permission="ACTION_PERMS['expense_budget.close']"
                       @click="closeBudget(row)">{{ actionLabel('close') }}</el-button>
            <el-button v-if="isActionVisible(actionById('delete'), row)" link type="danger"
                       data-testid="btn-delete-budget"
                       :data-permission="ACTION_PERMS['expense_budget.delete']"
                       @click="removeBudget(row)">{{ actionLabel('delete') }}</el-button>
          </template>
        </el-table-column>
      </el-table>
    </AppCard>

    <el-dialog v-model="dialog.visible" :title="dialog.id ? '编辑费用预算' : '新建费用预算'"
               width="560px" destroy-on-close>
      <el-form label-width="100px" size="small">
        <el-form-item label="预算编码">
          <el-input v-model="form.budget_code" :disabled="!!dialog.id"
                    data-testid="input-budget-code" />
        </el-form-item>
        <el-form-item label="预算名称">
          <el-input v-model="form.name" data-testid="input-budget-name" />
        </el-form-item>
        <el-form-item label="预算类型">
          <el-select v-model="form.budget_type" style="width: 200px">
            <el-option v-for="(label, value) in BUDGET_TYPES" :key="value"
                       :label="label" :value="value" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="form.budget_type === 'org'" label="组织 ID">
          <el-input-number v-model="form.org_id" :min="1" controls-position="right" />
        </el-form-item>
        <el-form-item v-if="form.budget_type === 'project'" label="项目 ID">
          <el-input-number v-model="form.project_id" :min="1" controls-position="right" />
        </el-form-item>
        <el-form-item v-if="form.budget_type === 'category'" label="类别 ID">
          <el-input-number v-model="form.category_id" :min="1" controls-position="right" />
        </el-form-item>
        <el-form-item v-if="form.budget_type === 'legal_entity'" label="法人 ID">
          <el-input-number v-model="form.legal_entity_id" :min="1" controls-position="right" />
        </el-form-item>
        <el-form-item label="预算期间">
          <el-date-picker v-model="form.period_start" type="date" value-format="YYYY-MM-DD"
                          placeholder="开始日期" style="width: 145px" />
          <span style="margin: 0 6px">~</span>
          <el-date-picker v-model="form.period_end" type="date" value-format="YYYY-MM-DD"
                          placeholder="结束日期" style="width: 145px" />
        </el-form-item>
        <el-form-item label="币种 ID">
          <el-input-number v-model="form.currency_id" :min="1" controls-position="right" />
        </el-form-item>
        <el-form-item label="预算额度">
          <el-input-number v-model="form.budget_amount" :min="0" :precision="2"
                           controls-position="right" data-testid="input-budget-amount" />
        </el-form-item>
        <el-form-item label="预警阈值(%)">
          <el-input-number v-model="form.warning_threshold_pct" :min="0" :max="100"
                           controls-position="right" />
        </el-form-item>
        <el-form-item v-if="!dialog.id" label="初始状态">
          <el-select v-model="form.status" style="width: 150px">
            <el-option label="草稿" value="draft" />
            <el-option label="生效中" value="active" />
          </el-select>
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="form.description" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="dialog.saving"
                   data-testid="btn-save-budget" @click="saveBudget">保存</el-button>
      </template>
    </el-dialog>
  </PageShell>
</template>

<script setup>
import { reactive, ref, onMounted } from 'vue'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { expenseApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'
import viewMetadata from '@/generated/expenseViewMetadata.json'

const message = useMessage()

const BUDGET_META = viewMetadata.expense_budget || {}
const UI_CONFIG = BUDGET_META.ui_view_config || {}
const LIST_CONFIG = UI_CONFIG.list || {}
const LIST_COLUMNS = LIST_CONFIG.columns || []
const FIELD_LABELS = BUDGET_META.field_labels || {}
const ENUM_OPTIONS = BUDGET_META.enum_options || {}
const ACTION_PERMS = BUDGET_META.action_permissions || {}
const BUDGET_TYPES = ENUM_OPTIONS.budget_type || {}
const BUDGET_STATUS = ENUM_OPTIONS.status || {}
const LIST_ACTIONS = LIST_CONFIG.actions || []
const createAction = LIST_ACTIONS.find((item) => item.id === 'create') || { label: '新建预算' }
const createActionLabel = createAction.label
const ROW_ACTIONS = LIST_ACTIONS.filter((item) => item.id !== 'create')

function fieldLabel(field) {
  return FIELD_LABELS[field] || field
}

function enumLabel(field, value) {
  return (ENUM_OPTIONS[field] || {})[value] ?? value
}

function actionPermissionKey(action) {
  const map = {
    create: 'expense_budget.create',
    edit: 'expense_budget.update',
    activate: 'expense_budget.activate',
    close: 'expense_budget.close',
    delete: 'expense_budget.delete'
  }
  return map[action.id] || `expense_budget.${action.id}`
}

function actionTestId(action) {
  const testIds = {
    create: 'btn-new-budget',
    close: 'btn-close-budget',
    delete: 'btn-delete-budget',
    edit: 'btn-edit-budget',
    activate: 'btn-activate-budget'
  }
  return testIds[action.id] || `btn-${action.id}-budget`
}

function actionById(id) {
  return LIST_ACTIONS.find((item) => item.id === id) || { id }
}

function actionLabel(id) {
  return actionById(id).label || id
}

function isActionVisible(action, row) {
  const condition = action.visible_when
  if (!condition) return true
  return row?.[condition.field] === condition.equals
}

async function onRowAction(action, row) {
  if (action.id === 'edit') return openDialog(row)
  if (action.id === 'close') return closeBudget(row)
  if (action.id === 'delete') return removeBudget(row)
  if (action.id === 'activate') return activateBudget(row)
}

const loading = ref(false)
const budgets = ref([])
const usageMap = reactive({})

const dialog = reactive({ visible: false, id: null, saving: false })
const form = reactive({
  budget_code: '', name: '', budget_type: 'global', legal_entity_id: null,
  org_id: null, project_id: null, category_id: null, period_start: '',
  period_end: '', currency_id: 1, budget_amount: 0, warning_threshold_pct: 80,
  status: 'active', description: ''
})

function fmtMoney(value) {
  const num = Number(value || 0)
  return Number.isFinite(num) ? num.toFixed(2) : '0.00'
}

function usageOf(row) {
  return usageMap[row.id] || { used_amount: 0, reserved_amount: 0, available_amount: 0 }
}

function statusTag(status) {
  if (status === 'active') return 'success'
  if (status === 'closed') return 'info'
  return 'warning'
}

async function loadUsage(items) {
  await Promise.all(items.map(async (item) => {
    try {
      const res = await expenseApi.getBudgetUsage(item.id)
      usageMap[item.id] = res?.data || res || {}
    } catch (e) {
      usageMap[item.id] = { used_amount: 0, reserved_amount: 0, available_amount: 0 }
    }
  }))
}

async function loadAll() {
  loading.value = true
  try {
    const res = await expenseApi.listBudgets({ limit: 200 })
    const data = res?.data || res || {}
    budgets.value = data.items || []
    await loadUsage(budgets.value)
  } catch (e) {
    message.error(e?.message || '加载预算失败')
  } finally {
    loading.value = false
  }
}

function resetForm(row) {
  Object.assign(form, {
    budget_code: row?.budget_code || '',
    name: row?.name || '',
    budget_type: row?.budget_type || 'global',
    legal_entity_id: row?.legal_entity_id ?? null,
    org_id: row?.org_id ?? null,
    project_id: row?.project_id ?? null,
    category_id: row?.category_id ?? null,
    period_start: row?.period_start || '',
    period_end: row?.period_end || '',
    currency_id: row?.currency_id ?? 1,
    budget_amount: row?.budget_amount ?? 0,
    warning_threshold_pct: row?.warning_threshold_pct ?? 80,
    status: row?.status || 'active',
    description: row?.description || ''
  })
}

function openDialog(row) {
  dialog.id = row?.id || null
  resetForm(row)
  dialog.visible = true
}

async function saveBudget() {
  if (!form.budget_code || !form.name || !form.period_start || !form.period_end) {
    message.warning('请填写预算编码、名称与预算期间')
    return
  }
  dialog.saving = true
  try {
    const payload = { ...form }
    if (dialog.id) {
      delete payload.budget_code
      delete payload.status
      await expenseApi.updateBudget(dialog.id, payload)
      message.success('预算已更新')
    } else {
      await expenseApi.createBudget(payload)
      message.success('预算已创建')
    }
    dialog.visible = false
    await loadAll()
  } catch (e) {
    message.error(e?.message || '保存预算失败')
  } finally {
    dialog.saving = false
  }
}

async function closeBudget(row) {
  try {
    await expenseApi.closeBudget(row.id)
    message.success('预算已关闭')
    await loadAll()
  } catch (e) {
    message.error(e?.message || '关闭预算失败')
  }
}

async function removeBudget(row) {
  try {
    await expenseApi.deleteBudget(row.id)
    message.success('预算已删除')
    await loadAll()
  } catch (e) {
    message.error(e?.message || '删除预算失败')
  }
}

async function activateBudget(row) {
  try {
    await expenseApi.updateBudget(row.id, { status: 'active' })
    message.success('预算已生效')
    await loadAll()
  } catch (e) {
    message.error(e?.message || '生效预算失败')
  }
}

onMounted(loadAll)
</script>
