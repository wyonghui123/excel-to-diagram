<!--
  费用政策管理（财务费控 P0 · 类别/政策/规则）
  依据: docs/specs/spec-finance-expense-control-2026-12-18.md §7 / §8.1
  · 政策草稿→生效→停用，规则挂接政策；类别 CRUD 与引用保护由服务端校验
-->
<template>
  <PageShell title="费用政策" subtitle="财务费控 · 费用类别、政策与限额规则">
    <template #title-bar-actions>
      <el-button :loading="loading" @click="loadAll">刷新</el-button>
      <el-button v-if="activeTab === 'policies'" type="primary"
                 data-testid="btn-new-policy" @click="openPolicyDialog()">
        新建政策
      </el-button>
      <el-button v-else type="primary" data-testid="btn-new-category"
                 @click="openCategoryDialog()">新建类别</el-button>
    </template>

    <AppCard>
      <el-tabs v-model="activeTab">
        <el-tab-pane label="费用政策" name="policies">
          <el-skeleton v-if="loading" :rows="4" animated />
          <el-empty v-else-if="!policies.length" description="暂无费用政策" />
          <el-table v-else :data="policies" size="small" stripe>
            <el-table-column prop="code" label="政策编码" width="130" />
            <el-table-column prop="name" label="名称" min-width="150" />
            <el-table-column prop="scope_type" label="范围" width="110" />
            <el-table-column prop="scope_id" label="范围 ID" width="80" />
            <el-table-column label="生效期" width="190">
              <template #default="{ row }">
                {{ row.effective_from }} ~ {{ row.effective_to || '长期' }}
              </template>
            </el-table-column>
            <el-table-column label="需审计" width="80">
              <template #default="{ row }">{{ row.audit_required ? '是' : '否' }}</template>
            </el-table-column>
            <el-table-column label="状态" width="95">
              <template #default="{ row }">
                <el-tag size="small" :type="policyTag(row.status)">
                  {{ POLICY_STATUS[row.status] || row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="270" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" data-testid="btn-rules"
                           @click="openRules(row)">规则</el-button>
                <el-button v-if="row.status === 'draft'" link type="primary"
                           @click="openPolicyDialog(row)">编辑</el-button>
                <el-button v-if="row.status === 'draft'" link type="success"
                           data-testid="btn-activate" @click="activatePolicy(row)">
                  激活
                </el-button>
                <el-button v-if="row.status === 'active'" link type="warning"
                           data-testid="btn-retire" @click="retirePolicy(row)">
                  停用
                </el-button>
                <el-button v-if="row.status === 'draft'" link type="danger"
                           @click="deletePolicy(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="费用类别" name="categories">
          <el-skeleton v-if="loading" :rows="4" animated />
          <el-empty v-else-if="!categories.length" description="暂无费用类别" />
          <el-table v-else :data="categories" size="small" stripe>
            <el-table-column prop="code" label="编码" width="150" />
            <el-table-column prop="name" label="名称" min-width="150" />
            <el-table-column prop="category_group" label="分组" width="110" />
            <el-table-column label="需票据" width="85">
              <template #default="{ row }">{{ row.receipt_required ? '是' : '否' }}</template>
            </el-table-column>
            <el-table-column label="个人垫付" width="95">
              <template #default="{ row }">
                {{ row.allow_personal_expense ? '是' : '否' }}
              </template>
            </el-table-column>
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="row.status === 'active' ? 'success' : 'info'">
                  {{ row.status === 'active' ? '启用' : '停用' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="160" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" @click="openCategoryDialog(row)">编辑</el-button>
                <el-button v-if="row.status === 'active'" link type="danger"
                           data-testid="btn-delete-category"
                           @click="deleteCategory(row)">停用</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </AppCard>

    <el-drawer v-model="rulesDrawer.visible" :title="`政策规则 · ${rulesDrawer.policy?.name || ''}`"
               size="680px">
      <el-form :inline="true" size="small">
        <el-form-item label="规则编码">
          <el-input v-model="ruleForm.rule_code" style="width: 110px" />
        </el-form-item>
        <el-form-item label="类型">
          <el-select v-model="ruleForm.rule_type" style="width: 165px"
                     data-testid="rule-type-select">
            <el-option v-for="(label, value) in RULE_TYPES" :key="value"
                       :label="label" :value="value" />
          </el-select>
        </el-form-item>
        <el-form-item label="类别">
          <el-select v-model="ruleForm.expense_category_id" clearable
                     style="width: 130px">
            <el-option v-for="c in categories" :key="c.id"
                       :label="c.name" :value="c.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="限额">
          <el-input-number v-model="ruleForm.limit_amount" :min="0"
                           :precision="2" style="width: 120px" />
        </el-form-item>
        <el-form-item label="严重度">
          <el-select v-model="ruleForm.severity" style="width: 110px">
            <el-option label="阻断" value="block" />
            <el-option label="警告" value="warn" />
            <el-option label="审计" value="audit" />
            <el-option label="少付" value="short_pay" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="ruleForm.saving"
                     data-testid="btn-add-rule" @click="addRule">添加规则</el-button>
        </el-form-item>
      </el-form>
      <el-empty v-if="!(rulesDrawer.policy?.rules || []).length"
                description="暂无规则" :image-size="50" />
      <el-table v-else :data="rulesDrawer.policy.rules" size="small" stripe>
        <el-table-column prop="rule_code" label="编码" width="100" />
        <el-table-column prop="rule_type" label="类型" width="150" />
        <el-table-column prop="expense_category_id" label="类别 ID" width="80" />
        <el-table-column prop="limit_amount" label="限额" width="90" />
        <el-table-column prop="limit_unit" label="单位" width="90" />
        <el-table-column prop="severity" label="严重度" width="85" />
        <el-table-column prop="status" label="状态" width="80" />
        <el-table-column label="操作" width="90">
          <template #default="{ row }">
            <el-button link type="danger" data-testid="btn-delete-rule"
                       @click="deleteRule(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-drawer>

    <el-dialog v-model="policyDialog.visible"
               :title="policyDialog.form.id ? '编辑政策' : '新建政策'" width="560px">
      <el-form label-width="100px">
        <el-form-item label="政策编码" required>
          <el-input v-model="policyDialog.form.code" data-testid="policy-code" />
        </el-form-item>
        <el-form-item label="名称" required>
          <el-input v-model="policyDialog.form.name" data-testid="policy-name" />
        </el-form-item>
        <el-form-item label="适用范围" required>
          <el-select v-model="policyDialog.form.scope_type" style="width: 100%">
            <el-option label="全局" value="global" />
            <el-option label="组织" value="org" />
            <el-option label="岗位" value="position" />
            <el-option label="法人主体" value="legal_entity" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="policyDialog.form.scope_type !== 'global'" label="范围 ID" required>
          <el-input-number v-model="policyDialog.form.scope_id" :min="1" />
        </el-form-item>
        <el-form-item label="生效日" required>
          <el-date-picker v-model="policyDialog.form.effective_from" type="date"
                          value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
        <el-form-item label="失效日">
          <el-date-picker v-model="policyDialog.form.effective_to" type="date"
                          value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
        <el-form-item label="需审计">
          <el-switch v-model="policyDialog.form.is_audit_required" />
        </el-form-item>
        <el-form-item label="票据门槛">
          <el-input-number v-model="policyDialog.form.receipt_threshold_amount"
                           :min="0" :precision="2" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="policyDialog.form.description" type="textarea" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="policyDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="policyDialog.saving"
                   data-testid="btn-save-policy" @click="savePolicy">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="categoryDialog.visible"
               :title="categoryDialog.form.id ? '编辑类别' : '新建类别'" width="480px">
      <el-form label-width="100px">
        <el-form-item label="编码" required>
          <el-input v-model="categoryDialog.form.code" :disabled="!!categoryDialog.form.id" />
        </el-form-item>
        <el-form-item label="名称" required>
          <el-input v-model="categoryDialog.form.name" data-testid="category-name" />
        </el-form-item>
        <el-form-item label="分组">
          <el-select v-model="categoryDialog.form.category_group" style="width: 100%">
            <el-option label="交通" value="transport" />
            <el-option label="住宿" value="lodging" />
            <el-option label="餐饮" value="meal" />
            <el-option label="办公" value="office" />
            <el-option label="其他" value="other" />
          </el-select>
        </el-form-item>
        <el-form-item label="需票据">
          <el-switch v-model="categoryDialog.form.is_receipt_required" />
        </el-form-item>
        <el-form-item label="允许个人垫付">
          <el-switch v-model="categoryDialog.form.is_allow_personal_expense" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="categoryDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="categoryDialog.saving"
                   data-testid="btn-save-category" @click="saveCategory">保存</el-button>
      </template>
    </el-dialog>
  </PageShell>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { expenseApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'
import { errorCopy } from '@/utils/errorCopy'

defineOptions({ name: 'ExpensePoliciesAdmin' })

const message = useMessage()
const activeTab = ref('policies')
const loading = ref(true)
const policies = ref([])
const categories = ref([])

const POLICY_STATUS = { draft: '草稿', active: '生效中', retired: '已停用' }
const RULE_TYPES = {
  limit_per_item: '单笔限额',
  limit_per_day: '按日限额',
  limit_per_trip: '按行程限额',
  limit_per_month: '按月限额',
  max_amount_total: '总额上限',
  receipt_required: '票据要求',
  duplicate_check: '重复检测',
  allow_personal_expense: '允许个人消费',
  city_level_limit: '城市等级标准',
  grade_limit: '职级标准',
  season_limit: '季节标准',
  project_restriction: '项目限制',
  funding_source_restriction: '资金来源限制',
  time_window: '时间窗口',
  custom: '自定义'
}

const rulesDrawer = reactive({ visible: false, policy: null })
const ruleForm = reactive({
  rule_code: '', rule_type: 'limit_per_item', expense_category_id: null,
  limit_amount: 0, severity: 'warn', saving: false
})
const policyDialog = reactive({
  visible: false, saving: false,
  form: {
    id: null, code: '', name: '', scope_type: 'global', scope_id: null,
    effective_from: '', effective_to: '', is_audit_required: false,
    receipt_threshold_amount: null, description: ''
  }
})
const categoryDialog = reactive({
  visible: false, saving: false,
  form: {
    id: null, code: '', name: '', category_group: 'other',
    is_receipt_required: false, is_allow_personal_expense: true
  }
})

function failText(result, fallback) {
  return errorCopy(result?.businessCode || result?.code, result?.message || fallback)
}

function policyTag(status) {
  if (status === 'active') return 'success'
  if (status === 'retired') return 'info'
  return 'warning'
}

async function loadPolicies() {
  const result = await expenseApi.listPolicies({ with_rules: 1 })
  if (!result?.success) {
    message.error?.(failText(result, '政策加载失败'))
    policies.value = []
    return
  }
  policies.value = result.data?.items || []
}

async function loadCategories() {
  const result = await expenseApi.listCategories({ include_inactive: 1 })
  if (!result?.success) {
    message.error?.(failText(result, '类别加载失败'))
    categories.value = []
    return
  }
  categories.value = result.data?.items || []
}

async function loadAll() {
  loading.value = true
  try {
    await Promise.all([loadPolicies(), loadCategories()])
  } finally {
    loading.value = false
  }
}

function openPolicyDialog(row) {
  const form = policyDialog.form
  if (row) {
    Object.assign(form, {
      id: row.id, code: row.code, name: row.name,
      scope_type: row.scope_type || 'global', scope_id: row.scope_id,
      effective_from: row.effective_from, effective_to: row.effective_to || '',
      is_audit_required: !!row.audit_required,
      receipt_threshold_amount: row.receipt_threshold_amount,
      description: row.description || ''
    })
  } else {
    Object.assign(form, {
      id: null, code: '', name: '', scope_type: 'global', scope_id: null,
      effective_from: new Date().toISOString().slice(0, 10), effective_to: '',
      is_audit_required: false, receipt_threshold_amount: null, description: ''
    })
  }
  policyDialog.visible = true
}

async function savePolicy() {
  const form = policyDialog.form
  if (!form.code || !form.name) {
    message.warning?.('请填写政策编码与名称')
    return
  }
  policyDialog.saving = true
  try {
    const payload = {
      code: form.code,
      name: form.name,
      scope_type: form.scope_type,
      scope_id: form.scope_id,
      effective_from: form.effective_from,
      effective_to: form.effective_to || null,
      is_audit_required: !!form.is_audit_required,
      receipt_threshold_amount: form.receipt_threshold_amount,
      description: form.description || null
    }
    const result = form.id
      ? await expenseApi.updatePolicy(form.id, payload)
      : await expenseApi.createPolicy(payload)
    if (!result?.success) {
      message.error?.(failText(result, '政策保存失败'))
      return
    }
    message.success?.('政策已保存')
    policyDialog.visible = false
    await loadPolicies()
  } catch (error) {
    message.error?.(error?.message || '政策保存失败')
  } finally {
    policyDialog.saving = false
  }
}

async function activatePolicy(row) {
  const result = await expenseApi.activatePolicy(row.id)
  if (!result?.success) {
    message.error?.(failText(result, '激活失败'))
    return
  }
  message.success?.('政策已生效')
  await loadPolicies()
}

async function retirePolicy(row) {
  const result = await expenseApi.retirePolicy(row.id)
  if (!result?.success) {
    message.error?.(failText(result, '停用失败'))
    return
  }
  message.success?.('政策已停用')
  await loadPolicies()
}

async function deletePolicy(row) {
  const result = await expenseApi.deletePolicy(row.id)
  if (!result?.success) {
    message.error?.(failText(result, '删除失败'))
    return
  }
  message.success?.('政策已删除')
  await loadPolicies()
}

function openRules(row) {
  rulesDrawer.policy = { ...row, rules: row.rules || [] }
  rulesDrawer.visible = true
  if (!row.rules) loadRules(row.id)
}

async function loadRules(policyId) {
  const result = await expenseApi.listPolicyRules(policyId)
  if (!result?.success) {
    message.error?.(failText(result, '规则加载失败'))
    return
  }
  rulesDrawer.policy = {
    ...rulesDrawer.policy,
    rules: result.data?.items || []
  }
}

async function addRule() {
  const policyId = rulesDrawer.policy?.id
  if (!policyId) return
  if (!ruleForm.rule_code) {
    message.warning?.('请填写规则编码')
    return
  }
  ruleForm.saving = true
  try {
    const result = await expenseApi.createPolicyRule(policyId, {
      rule_code: ruleForm.rule_code,
      rule_type: ruleForm.rule_type,
      expense_category_id: ruleForm.expense_category_id,
      limit_amount: ruleForm.limit_amount,
      severity: ruleForm.severity
    })
    if (!result?.success) {
      message.error?.(failText(result, '规则添加失败'))
      return
    }
    message.success?.('规则已添加')
    ruleForm.rule_code = ''
    await loadRules(policyId)
    await loadPolicies()
  } catch (error) {
    message.error?.(error?.message || '规则添加失败')
  } finally {
    ruleForm.saving = false
  }
}

async function deleteRule(rule) {
  const policyId = rulesDrawer.policy?.id
  if (!policyId) return
  const result = await expenseApi.deletePolicyRule(policyId, rule.id)
  if (!result?.success) {
    message.error?.(failText(result, '规则删除失败'))
    return
  }
  message.success?.('规则已删除')
  await loadRules(policyId)
  await loadPolicies()
}

function openCategoryDialog(row) {
  const form = categoryDialog.form
  if (row) {
    Object.assign(form, {
      id: row.id, code: row.code, name: row.name,
      category_group: row.category_group || 'other',
      is_receipt_required: !!row.receipt_required,
      is_allow_personal_expense: !!row.allow_personal_expense
    })
  } else {
    Object.assign(form, {
      id: null, code: '', name: '', category_group: 'other',
      is_receipt_required: false, is_allow_personal_expense: true
    })
  }
  categoryDialog.visible = true
}

async function saveCategory() {
  const form = categoryDialog.form
  if (!form.code || !form.name) {
    message.warning?.('请填写类别编码与名称')
    return
  }
  categoryDialog.saving = true
  try {
    const payload = {
      code: form.code,
      name: form.name,
      category_group: form.category_group,
      is_receipt_required: !!form.is_receipt_required,
      is_allow_personal_expense: !!form.is_allow_personal_expense
    }
    const result = form.id
      ? await expenseApi.updateCategory(form.id, payload)
      : await expenseApi.createCategory(payload)
    if (!result?.success) {
      message.error?.(failText(result, '类别保存失败'))
      return
    }
    message.success?.('类别已保存')
    categoryDialog.visible = false
    await loadCategories()
  } catch (error) {
    message.error?.(error?.message || '类别保存失败')
  } finally {
    categoryDialog.saving = false
  }
}

async function deleteCategory(row) {
  const result = await expenseApi.deleteCategory(row.id)
  if (!result?.success) {
    message.error?.(failText(result, '类别停用失败'))
    return
  }
  message.success?.('类别已停用')
  await loadCategories()
}

onMounted(loadAll)
</script>

<style scoped>
.section-title {
  margin: 16px 0 8px;
  font-weight: 600;
}
</style>
