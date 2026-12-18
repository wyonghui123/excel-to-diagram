<!--
  我的报销（财务费控 P0 · 员工自助）
  依据: docs/specs/spec-finance-expense-control-2026-12-18.md §7 / §8.2
  · 仅操作本人报销单（requester 由服务端强制，越权统一 404）
  · 可建单/维护明细与分摊/提交/撤回/绑定票据/查看政策发现
  · 助手接口只读，不改变单据状态
-->
<template>
  <PageShell title="我的报销" subtitle="员工自助 · 费用报销与政策合规">
    <template #title-bar-actions>
      <el-button :loading="loading" @click="loadAll">刷新</el-button>
      <el-button type="primary" data-testid="btn-new-claim" @click="openCreate">
        新建报销
      </el-button>
    </template>

    <AppCard title="报销单">
      <div class="toolbar">
        <el-select v-model="filters.status" placeholder="全部状态" clearable
                   style="width: 160px" @change="loadClaims">
          <el-option v-for="(label, value) in STATUS_LABELS" :key="value"
                     :label="label" :value="value" />
        </el-select>
        <el-input v-model="filters.keyword" placeholder="单号 / 标题"
                  clearable style="width: 220px" @keyup.enter="loadClaims" />
        <el-button @click="loadClaims">查询</el-button>
      </div>

      <el-alert v-if="loadError" :title="loadError" type="error"
                :closable="false" show-icon />
      <el-skeleton v-else-if="loading" :rows="5" animated />
      <el-empty v-else-if="!claims.length" description="暂无报销单，点击右上角「新建报销」" />
      <el-table v-else :data="claims" size="small" stripe>
        <el-table-column prop="claim_no" label="单号" min-width="150" />
        <el-table-column prop="title" label="标题" min-width="160" />
        <el-table-column label="状态" width="130">
          <template #default="{ row }">
            <el-tag size="small" :type="statusTag(row.status)">
              {{ STATUS_LABELS[row.status] || row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="total_claimed_amount" label="申请金额" width="110" />
        <el-table-column prop="net_payable_amount" label="净应付" width="110" />
        <el-table-column prop="created_at" label="创建时间" width="170" />
        <el-table-column label="操作" width="240" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" data-testid="btn-view"
                       @click="openDetail(row.id)">查看</el-button>
            <el-button v-if="isEditable(row)" link type="primary"
                       data-testid="btn-submit" @click="submitClaim(row)">提交</el-button>
            <el-button v-if="canWithdraw(row)" link type="warning"
                       @click="withdrawClaim(row)">撤回</el-button>
            <el-button v-if="row.status === 'draft'" link type="danger"
                       @click="removeDraft(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </AppCard>

    <AppCard title="费用助手（只读）">
      <div class="toolbar">
        <el-input v-model="assistant.question" placeholder="例如：我有几张待审批报销单？"
                  style="width: 360px" data-testid="assistant-input"
                  @keyup.enter="askAssistant" />
        <el-button :loading="assistant.loading" data-testid="assistant-ask"
                   @click="askAssistant">提问</el-button>
      </div>
      <div v-if="assistant.answer" class="assistant-answer" data-testid="assistant-answer">
        {{ assistant.answer }}
      </div>
    </AppCard>

    <el-drawer v-model="detail.visible" title="报销单详情" size="720px">
      <el-skeleton v-if="detail.loading" :rows="6" animated />
      <template v-else-if="detail.claim">
        <el-descriptions :column="2" size="small" border>
          <el-descriptions-item label="单号">{{ detail.claim.claim_no }}</el-descriptions-item>
          <el-descriptions-item label="状态">
            {{ STATUS_LABELS[detail.claim.status] || detail.claim.status }}
          </el-descriptions-item>
          <el-descriptions-item label="标题">{{ detail.claim.title }}</el-descriptions-item>
          <el-descriptions-item label="申请金额">
            {{ detail.claim.total_claimed_amount }}
          </el-descriptions-item>
          <el-descriptions-item label="净应付">
            {{ detail.claim.net_payable_amount }}
          </el-descriptions-item>
          <el-descriptions-item label="业务事由">
            {{ detail.claim.business_purpose || '-' }}
          </el-descriptions-item>
        </el-descriptions>

        <div class="section-title">明细</div>
        <el-table :data="detail.claim.lines || []" size="small" stripe>
          <el-table-column prop="line_no" label="#" width="50" />
          <el-table-column prop="expense_date" label="日期" width="110" />
          <el-table-column prop="description" label="摘要" min-width="140" />
          <el-table-column prop="original_amount" label="原币金额" width="100" />
          <el-table-column prop="claim_amount" label="报销金额" width="100" />
          <el-table-column prop="funding_source" label="资金来源" width="130" />
          <el-table-column label="票据" width="100">
            <template #default="{ row }">
              {{ RECEIPT_LABELS[row.receipt_status] || row.receipt_status || '-' }}
            </template>
          </el-table-column>
          <el-table-column label="政策" width="110">
            <template #default="{ row }">
              {{ POLICY_LABELS[row.policy_status] || row.policy_status || '-' }}
            </template>
          </el-table-column>
        </el-table>

        <template v-if="isDetailEditable">
          <div class="section-title">新增明细</div>
          <el-form :inline="true" size="small">
            <el-form-item label="类别">
              <el-select v-model="lineForm.expense_category_id" style="width: 150px">
                <el-option v-for="c in options.categories" :key="c.id"
                           :label="c.name" :value="c.id" />
              </el-select>
            </el-form-item>
            <el-form-item label="日期">
              <el-date-picker v-model="lineForm.expense_date" type="date"
                              value-format="YYYY-MM-DD" style="width: 140px" />
            </el-form-item>
            <el-form-item label="摘要">
              <el-input v-model="lineForm.description" style="width: 140px" />
            </el-form-item>
            <el-form-item label="金额">
              <el-input-number v-model="lineForm.original_amount" :min="0.01"
                               :precision="2" style="width: 130px" />
            </el-form-item>
            <el-form-item label="资金来源">
              <el-select v-model="lineForm.funding_source" style="width: 150px">
                <el-option v-for="s in fundingOptions" :key="s.code"
                           :label="s.name" :value="s.code" />
              </el-select>
            </el-form-item>
            <el-form-item>
              <el-button type="primary" data-testid="btn-add-line"
                         @click="addLine">添加明细</el-button>
            </el-form-item>
          </el-form>

          <div class="section-title">绑定票据</div>
          <el-form :inline="true" size="small">
            <el-form-item label="明细">
              <el-select v-model="receiptForm.line_id" style="width: 180px">
                <el-option v-for="line in detail.claim.lines" :key="line.id"
                           :label="`#${line.line_no} ${line.description || ''}`"
                           :value="line.id" />
              </el-select>
            </el-form-item>
            <el-form-item label="附件 ID">
              <el-input-number v-model="receiptForm.attachment_id" :min="1"
                               style="width: 130px" />
            </el-form-item>
            <el-form-item>
              <el-button data-testid="btn-bind-receipt" @click="bindReceipt">
                绑定票据
              </el-button>
            </el-form-item>
          </el-form>
        </template>

        <template v-if="(detail.claim.findings || []).length">
          <div class="section-title">合规发现</div>
          <el-table :data="detail.claim.findings" size="small" stripe>
            <el-table-column prop="finding_type" label="类型" width="150" />
            <el-table-column prop="severity" label="严重度" width="90" />
            <el-table-column prop="status" label="状态" width="90" />
            <el-table-column prop="message" label="说明" min-width="200" />
          </el-table>
        </template>

        <template v-if="(detail.claim.payments || []).length">
          <div class="section-title">付款指令</div>
          <el-table :data="detail.claim.payments" size="small" stripe>
            <el-table-column prop="payment_no" label="付款单号" width="160" />
            <el-table-column prop="payee_type" label="收款方" width="110" />
            <el-table-column prop="payment_amount" label="金额" width="100" />
            <el-table-column prop="status" label="状态" width="110" />
          </el-table>
        </template>
      </template>
    </el-drawer>

    <el-dialog v-model="createDialog.visible" title="新建报销" width="560px">
      <el-form label-width="96px">
        <el-form-item label="标题" required>
          <el-input v-model="createDialog.form.title" data-testid="claim-title" />
        </el-form-item>
        <el-form-item label="业务事由">
          <el-input v-model="createDialog.form.business_purpose" type="textarea" />
        </el-form-item>
        <el-form-item label="费用类别" required>
          <el-select v-model="createDialog.form.expense_category_id" style="width: 100%">
            <el-option v-for="c in options.categories" :key="c.id"
                       :label="c.name" :value="c.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="日期" required>
          <el-date-picker v-model="createDialog.form.expense_date" type="date"
                          value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
        <el-form-item label="金额" required>
          <el-input-number v-model="createDialog.form.original_amount" :min="0.01"
                           :precision="2" />
        </el-form-item>
        <el-form-item label="资金来源" required>
          <el-select v-model="createDialog.form.funding_source" style="width: 100%">
            <el-option v-for="s in fundingOptions" :key="s.code"
                       :label="s.name" :value="s.code" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="createDialog.saving"
                   data-testid="btn-create-confirm" @click="createClaim">保存草稿</el-button>
      </template>
    </el-dialog>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { selfServiceApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'
import { errorCopy } from '@/utils/errorCopy'

defineOptions({ name: 'MyExpenses' })

const message = useMessage()

const STATUS_LABELS = {
  draft: '草稿',
  submitted: '已提交',
  pending_approval: '待审批',
  audit_pending: '待审计',
  approved: '已批准',
  ready_for_payment: '待付款',
  paid: '已付款',
  closed: '已关闭',
  returned: '已退回',
  rejected: '已拒绝',
  withdrawn: '已撤回',
  cancelled: '已取消'
}
const RECEIPT_LABELS = {
  missing: '缺票据', attached: '已附票据', verified: '已验真', waived: '已豁免'
}
const POLICY_LABELS = {
  unchecked: '未检查', compliant: '合规', warning: '警告', violated: '违规', waived: '已豁免'
}

const loading = ref(true)
const loadError = ref('')
const claims = ref([])
const options = reactive({ categories: [], currencies: [], enums: {}, policies: [] })
const filters = reactive({ status: '', keyword: '' })

const detail = reactive({ visible: false, loading: false, claim: null })
const lineForm = reactive({
  expense_category_id: null, expense_date: '', description: '',
  original_amount: 100, funding_source: 'employee_personal', project_id: null
})
const receiptForm = reactive({ line_id: null, attachment_id: 1 })
const createDialog = reactive({
  visible: false, saving: false,
  form: {
    title: '', business_purpose: '', expense_category_id: null,
    expense_date: '', original_amount: 100, funding_source: 'employee_personal'
  }
})
const assistant = reactive({ question: '', answer: '', loading: false })

const fundingOptions = computed(() => {
  const list = options.enums?.expense_funding_source || []
  if (list.length) return list
  return [
    { code: 'employee_personal', name: '员工个人垫付' },
    { code: 'corporate_card', name: '公司卡' },
    { code: 'corporate_paid', name: '企业直付' }
  ]
})

function failText(result, fallback) {
  return errorCopy(result?.businessCode || result?.code, result?.message || fallback)
}

function isEditable(row) {
  return row && (row.status === 'draft' || row.status === 'returned')
}

function canWithdraw(row) {
  return row && ['submitted', 'pending_approval'].includes(row.status)
}

const isDetailEditable = computed(() => isEditable(detail.claim))

function statusTag(status) {
  if (['paid', 'closed'].includes(status)) return 'success'
  if (['rejected', 'cancelled'].includes(status)) return 'danger'
  if (['returned', 'withdrawn'].includes(status)) return 'info'
  if (['pending_approval', 'audit_pending', 'ready_for_payment'].includes(status)) return 'warning'
  return ''
}

async function loadOptions() {
  const result = await selfServiceApi.listExpenseOptions()
  if (!result?.success) return
  const data = result.data || {}
  options.categories = data.categories || []
  options.currencies = data.currencies || []
  options.enums = data.enums || {}
  options.policies = data.policies || []
  const baseCurrency = data.base_currency_id || 1
  if (!createDialog.form.expense_category_id && options.categories.length) {
    createDialog.form.expense_category_id = options.categories[0].id
  }
  if (!lineForm.expense_category_id && options.categories.length) {
    lineForm.expense_category_id = options.categories[0].id
  }
  if (!createDialog.form.expense_date) {
    createDialog.form.expense_date = new Date().toISOString().slice(0, 10)
  }
  if (!lineForm.expense_date) {
    lineForm.expense_date = new Date().toISOString().slice(0, 10)
  }
  options.base_currency_id = baseCurrency
}

async function loadClaims() {
  loading.value = true
  loadError.value = ''
  try {
    const params = {}
    if (filters.status) params.status = filters.status
    if (filters.keyword) params.keyword = filters.keyword
    const result = await selfServiceApi.listMyExpenses(params)
    if (!result?.success) {
      loadError.value = failText(result, '报销单加载失败')
      claims.value = []
      return
    }
    claims.value = result.data?.items || []
  } catch (error) {
    loadError.value = error?.message || '报销单加载失败'
  } finally {
    loading.value = false
  }
}

async function loadAll() {
  await Promise.all([loadOptions(), loadClaims()])
}

function openCreate() {
  createDialog.visible = true
}

function buildPayload(form) {
  const payload = {
    title: form.title,
    business_purpose: form.business_purpose || undefined,
    currency_id: options.base_currency_id || 1,
    lines: [{
      expense_category_id: form.expense_category_id,
      expense_date: form.expense_date,
      description: form.title,
      original_amount: form.original_amount,
      funding_source: form.funding_source
    }]
  }
  return payload
}

async function createClaim() {
  if (!createDialog.form.title) {
    message.warning?.('请填写标题')
    return
  }
  createDialog.saving = true
  try {
    const result = await selfServiceApi.createMyExpense(
      buildPayload(createDialog.form))
    if (!result?.success) {
      message.error?.(failText(result, '创建失败'))
      return
    }
    message.success?.('草稿已创建')
    createDialog.visible = false
    createDialog.form.title = ''
    createDialog.form.business_purpose = ''
    await loadClaims()
  } catch (error) {
    message.error?.(error?.message || '创建失败')
  } finally {
    createDialog.saving = false
  }
}

async function openDetail(id) {
  detail.visible = true
  detail.loading = true
  detail.claim = null
  try {
    const result = await selfServiceApi.getMyExpense(id)
    if (!result?.success) {
      message.error?.(failText(result, '详情加载失败'))
      return
    }
    detail.claim = result.data
    if (detail.claim?.lines?.length) {
      receiptForm.line_id = detail.claim.lines[0].id
    }
  } catch (error) {
    message.error?.(error?.message || '详情加载失败')
  } finally {
    detail.loading = false
  }
}

async function refreshDetail() {
  if (!detail.claim?.id) return
  const result = await selfServiceApi.getMyExpense(detail.claim.id)
  if (result?.success) detail.claim = result.data
}

async function addLine() {
  const claimId = detail.claim?.id
  if (!claimId) return
  const payload = { ...lineForm, original_amount: Number(lineForm.original_amount) }
  const result = await selfServiceApi.addMyExpenseLine(claimId, payload)
  if (!result?.success) {
    message.error?.(failText(result, '添加明细失败'))
    return
  }
  message.success?.('明细已添加')
  lineForm.description = ''
  await refreshDetail()
  await loadClaims()
}

async function bindReceipt() {
  const claimId = detail.claim?.id
  if (!claimId || !receiptForm.line_id) {
    message.warning?.('请选择明细')
    return
  }
  const result = await selfServiceApi.bindMyExpenseReceipt(claimId, {
    line_id: receiptForm.line_id,
    attachment_id: receiptForm.attachment_id
  })
  if (!result?.success) {
    message.error?.(failText(result, '绑定票据失败'))
    return
  }
  message.success?.('票据已绑定')
  await refreshDetail()
  await loadClaims()
}

async function submitClaim(row) {
  const result = await selfServiceApi.submitMyExpense(row.id)
  if (!result?.success) {
    message.error?.(failText(result, '提交失败'))
    return
  }
  message.success?.('已提交')
  await loadClaims()
  if (detail.visible && detail.claim?.id === row.id) await refreshDetail()
}

async function withdrawClaim(row) {
  const result = await selfServiceApi.withdrawMyExpense(row.id, '本人撤回')
  if (!result?.success) {
    message.error?.(failText(result, '撤回失败'))
    return
  }
  message.success?.('已撤回')
  await loadClaims()
}

async function removeDraft(row) {
  const result = await selfServiceApi.deleteMyExpense(row.id)
  if (!result?.success) {
    message.error?.(failText(result, '删除失败'))
    return
  }
  message.success?.('草稿已删除')
  await loadClaims()
}

async function askAssistant() {
  assistant.loading = true
  try {
    const result = await selfServiceApi.askExpenseAssistant(assistant.question)
    if (!result?.success) {
      message.error?.(failText(result, '助手暂不可用'))
      return
    }
    assistant.answer = result.data?.answer || ''
  } catch (error) {
    message.error?.(error?.message || '助手暂不可用')
  } finally {
    assistant.loading = false
  }
}

onMounted(loadAll)
</script>

<style scoped>
.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}
.section-title {
  margin: 16px 0 8px;
  font-weight: 600;
}
.assistant-answer {
  margin-top: 8px;
  padding: 8px 12px;
  background: var(--el-fill-color-light, #f5f7fa);
  border-radius: 4px;
}
</style>
