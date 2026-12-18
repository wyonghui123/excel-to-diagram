<!--
  费用报销管理（财务费控 P0 · 主管/财务/审计）
  依据: docs/specs/spec-finance-expense-control-2026-12-18.md §7 / §8.1
  · 报销队列筛选（状态/关键字）+ 详情（明细/发现/快照/付款）
  · 审批通过/退回/拒绝、审计动作（少付/调整/豁免票据/批准/退回/拒绝）
  · 合规发现处理（豁免/确认/驳回，block 不可豁免由服务端校验）
  · 付款指令导出批次与回执登记、汇总报表
-->
<template>
  <PageShell title="费用报销管理" subtitle="财务费控 · 审批、审计、付款与汇总">
    <template #title-bar-actions>
      <el-button :loading="loading" @click="refreshActive">刷新</el-button>
      <el-button v-if="activeTab === 'payments'" data-testid="btn-export-batch"
                 @click="exportBatch">批量导出待付款</el-button>
    </template>

    <AppCard>
      <el-tabs v-model="activeTab">
        <el-tab-pane label="报销队列" name="claims">
          <div class="toolbar">
            <el-select v-model="claimFilters.status" placeholder="全部状态" clearable
                       style="width: 170px" @change="loadClaims">
              <el-option v-for="(label, value) in STATUS_LABELS" :key="value"
                         :label="label" :value="value" />
            </el-select>
            <el-input v-model="claimFilters.keyword" placeholder="单号 / 标题"
                      clearable style="width: 220px" @keyup.enter="loadClaims" />
            <el-input v-model="claimFilters.org_id" placeholder="组织 ID"
                      clearable style="width: 120px" />
            <el-button data-testid="btn-query-claims" @click="loadClaims">查询</el-button>
          </div>

          <el-alert v-if="loadError" :title="loadError" type="error"
                    :closable="false" show-icon />
          <el-skeleton v-else-if="loading" :rows="5" animated />
          <el-empty v-else-if="!claims.length" description="暂无报销单" />
          <el-table v-else :data="claims" size="small" stripe>
            <el-table-column prop="claim_no" label="单号" min-width="150" />
            <el-table-column prop="title" label="标题" min-width="150" />
            <el-table-column prop="requester_employee_id" label="报销人" width="90" />
            <el-table-column label="状态" width="115">
              <template #default="{ row }">
                <el-tag size="small" :type="statusTag(row.status)">
                  {{ STATUS_LABELS[row.status] || row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="total_claimed_amount" label="申请" width="95" />
            <el-table-column prop="total_approved_amount" label="核准" width="95" />
            <el-table-column prop="net_payable_amount" label="净应付" width="95" />
            <el-table-column prop="audit_required" label="需审计" width="80">
              <template #default="{ row }">{{ row.audit_required ? '是' : '否' }}</template>
            </el-table-column>
            <el-table-column label="操作" width="330" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" data-testid="btn-detail"
                           @click="openDetail(row.id)">详情</el-button>
                <el-button v-if="row.status === 'pending_approval'" link type="success"
                           data-testid="btn-approve" @click="approveClaim(row)">通过</el-button>
                <el-button v-if="row.status === 'pending_approval'" link type="warning"
                           data-testid="btn-return" @click="returnClaim(row)">退回</el-button>
                <el-button v-if="row.status === 'pending_approval'" link type="danger"
                           data-testid="btn-reject" @click="rejectClaim(row)">拒绝</el-button>
                <el-button v-if="row.status === 'audit_pending'" link type="primary"
                           data-testid="btn-audit" @click="openAuditDialog(row)">审计</el-button>
                <el-button link type="primary" data-testid="btn-recheck"
                           @click="recheckClaim(row)">重检</el-button>
                <el-button link type="primary" data-testid="btn-ai"
                           @click="aiReview(row)">AI 复核</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="付款指令" name="payments">
          <div class="toolbar">
            <el-select v-model="paymentFilters.status" placeholder="全部状态" clearable
                       style="width: 150px" @change="loadPayments">
              <el-option v-for="(label, value) in PAYMENT_STATUS_LABELS" :key="value"
                         :label="label" :value="value" />
            </el-select>
            <el-select v-model="paymentFilters.payee_type" placeholder="收款方" clearable
                       style="width: 140px" @change="loadPayments">
              <el-option label="员工" value="employee" />
              <el-option label="发卡行" value="card_issuer" />
            </el-select>
            <el-input v-model="paymentFilters.keyword" placeholder="付款单号"
                      clearable style="width: 200px" @keyup.enter="loadPayments" />
            <el-button @click="loadPayments">查询</el-button>
          </div>
          <el-skeleton v-if="paymentsLoading" :rows="4" animated />
          <el-empty v-else-if="!payments.length" description="暂无付款指令" />
          <el-table v-else :data="payments" size="small" stripe>
            <el-table-column prop="payment_no" label="付款单号" width="165" />
            <el-table-column prop="claim_id" label="报销单 ID" width="95" />
            <el-table-column label="收款方" width="95">
              <template #default="{ row }">
                {{ row.payee_type === 'card_issuer' ? '发卡行' : '员工' }}
              </template>
            </el-table-column>
            <el-table-column prop="payment_amount" label="金额" width="100" />
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag size="small" :type="paymentTag(row.status)">
                  {{ PAYMENT_STATUS_LABELS[row.status] || row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="export_batch_no" label="导出批次" width="160" />
            <el-table-column prop="paid_at" label="付款时间" width="160" />
            <el-table-column label="操作" width="200" fixed="right">
              <template #default="{ row }">
                <el-button v-if="row.status === 'pending'" link type="primary"
                           data-testid="btn-export" @click="exportPayment(row)">
                  导出
                </el-button>
                <el-button v-if="row.status === 'exported'" link type="success"
                           data-testid="btn-receipt" @click="openReceiptDialog(row)">
                  登记回执
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="汇总报表" name="reports">
          <el-skeleton v-if="reportLoading" :rows="4" animated />
          <template v-else>
            <div class="section-title">按状态汇总</div>
            <el-empty v-if="!report.by_status.length" description="暂无数据" :image-size="50" />
            <el-table v-else :data="report.by_status" size="small" stripe>
              <el-table-column prop="status" label="状态" width="150" />
              <el-table-column prop="claim_count" label="单量" width="90" />
              <el-table-column prop="claimed_amount" label="申请金额" width="120" />
              <el-table-column prop="approved_amount" label="核准金额" width="120" />
            </el-table>
            <div class="section-title">按费用类别汇总</div>
            <el-empty v-if="!report.by_category.length" description="暂无数据" :image-size="50" />
            <el-table v-else :data="report.by_category" size="small" stripe>
              <el-table-column prop="category_name" label="费用类别" min-width="150" />
              <el-table-column prop="line_count" label="明细数" width="90" />
              <el-table-column prop="claimed_amount" label="申请金额" width="120" />
              <el-table-column prop="approved_amount" label="核准金额" width="120" />
            </el-table>
          </template>
        </el-tab-pane>
      </el-tabs>
    </AppCard>

    <el-drawer v-model="detail.visible" title="报销单详情" size="760px">
      <el-skeleton v-if="detail.loading" :rows="6" animated />
      <template v-else-if="detail.claim">
        <el-descriptions :column="2" size="small" border>
          <el-descriptions-item label="单号">{{ detail.claim.claim_no }}</el-descriptions-item>
          <el-descriptions-item label="状态">
            {{ STATUS_LABELS[detail.claim.status] || detail.claim.status }}
          </el-descriptions-item>
          <el-descriptions-item label="标题">{{ detail.claim.title }}</el-descriptions-item>
          <el-descriptions-item label="报销人">
            {{ detail.claim.requester_employee_id }}
          </el-descriptions-item>
          <el-descriptions-item label="申请金额">
            {{ detail.claim.total_claimed_amount }}
          </el-descriptions-item>
          <el-descriptions-item label="核准金额">
            {{ detail.claim.total_approved_amount }}
          </el-descriptions-item>
          <el-descriptions-item label="少付金额">
            {{ detail.claim.total_short_paid_amount }}
          </el-descriptions-item>
          <el-descriptions-item label="净应付">
            {{ detail.claim.net_payable_amount }}
          </el-descriptions-item>
        </el-descriptions>

        <div class="section-title">明细</div>
        <el-table :data="detail.claim.lines || []" size="small" stripe>
          <el-table-column prop="line_no" label="#" width="50" />
          <el-table-column prop="expense_date" label="日期" width="105" />
          <el-table-column prop="description" label="摘要" min-width="130" />
          <el-table-column prop="original_amount" label="原币" width="90" />
          <el-table-column prop="claim_amount" label="申请" width="90" />
          <el-table-column prop="approved_amount" label="核准" width="90" />
          <el-table-column prop="funding_source" label="资金来源" width="130" />
          <el-table-column prop="line_status" label="行状态" width="95" />
        </el-table>

        <div class="section-title">合规发现</div>
        <el-empty v-if="!(detail.claim.findings || []).length"
                  description="无合规发现" :image-size="50" />
        <el-table v-else :data="detail.claim.findings" size="small" stripe>
          <el-table-column prop="finding_type" label="类型" width="140" />
          <el-table-column prop="severity" label="严重度" width="85" />
          <el-table-column prop="status" label="状态" width="85" />
          <el-table-column prop="message" label="说明" min-width="180" />
          <el-table-column label="操作" width="170">
            <template #default="{ row }">
              <template v-if="row.status === 'open'">
                <el-button v-if="row.severity !== 'block'" link type="primary"
                           data-testid="btn-resolve-waive"
                           @click="resolveFinding(row, 'waive')">豁免</el-button>
                <el-button link type="primary" data-testid="btn-resolve-confirm"
                           @click="resolveFinding(row, 'resolve')">确认</el-button>
              </template>
            </template>
          </el-table-column>
        </el-table>

        <div class="section-title">政策快照</div>
        <div class="snapshot-box" data-testid="policy-snapshot">
          {{ snapshotText || '暂无快照（提交后生成）' }}
        </div>

        <div class="section-title">付款指令</div>
        <el-empty v-if="!(detail.claim.payments || []).length"
                  description="暂无付款指令" :image-size="50" />
        <el-table v-else :data="detail.claim.payments" size="small" stripe>
          <el-table-column prop="payment_no" label="付款单号" width="160" />
          <el-table-column prop="payee_type" label="收款方" width="100" />
          <el-table-column prop="payment_amount" label="金额" width="100" />
          <el-table-column prop="status" label="状态" width="110" />
        </el-table>
      </template>
    </el-drawer>

    <el-dialog v-model="auditDialog.visible" title="审计动作" width="520px">
      <el-form label-width="96px">
        <el-form-item label="动作" required>
          <el-select v-model="auditDialog.form.action" style="width: 100%"
                     data-testid="audit-action-select">
            <el-option label="批准" value="approve" />
            <el-option label="少付" value="short_pay" />
            <el-option label="调整金额" value="adjust_amount" />
            <el-option label="豁免票据" value="waive_receipt" />
            <el-option label="退回" value="return" />
            <el-option label="拒绝" value="reject" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="needsLine" label="明细">
          <el-select v-model="auditDialog.form.line_id" style="width: 100%">
            <el-option v-for="line in auditDialog.lines" :key="line.id"
                       :label="`#${line.line_no} ${line.description || ''}（核准 ${line.approved_amount}）`"
                       :value="line.id" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="needsAmount" label="金额">
          <el-input-number v-model="auditDialog.form.amount" :min="0"
                           :precision="2" style="width: 100%" />
        </el-form-item>
        <el-form-item label="原因" :required="auditDialog.form.action !== 'approve'">
          <el-input v-model="auditDialog.form.reason" type="textarea"
                    data-testid="audit-reason" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="auditDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="auditDialog.saving"
                   data-testid="btn-audit-confirm" @click="submitAuditAction">
          提交
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="receiptDialog.visible" title="登记付款回执" width="480px">
      <el-form label-width="96px">
        <el-form-item label="付款单">
          {{ receiptDialog.payment?.payment_no }}（{{ receiptDialog.payment?.payment_amount }}）
        </el-form-item>
        <el-form-item label="结果">
          <el-select v-model="receiptDialog.form.status" style="width: 100%">
            <el-option label="成功" value="paid" />
            <el-option label="失败" value="failed" />
          </el-select>
        </el-form-item>
        <el-form-item label="银行流水号">
          <el-input v-model="receiptDialog.form.payment_reference"
                    data-testid="receipt-reference" />
        </el-form-item>
        <el-form-item v-if="receiptDialog.form.status === 'failed'" label="失败原因">
          <el-input v-model="receiptDialog.form.failure_reason" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="receiptDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="receiptDialog.saving"
                   data-testid="btn-receipt-confirm" @click="submitReceipt">
          提交回执
        </el-button>
      </template>
    </el-dialog>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { expenseApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'
import { errorCopy } from '@/utils/errorCopy'

defineOptions({ name: 'ExpenseClaimsAdmin' })

const props = defineProps({
  initialTab: { type: String, default: 'claims' }
})

const message = useMessage()
const activeTab = ref(props.initialTab || 'claims')
const loading = ref(true)
const loadError = ref('')
const claims = ref([])
const claimFilters = reactive({ status: '', keyword: '', org_id: '' })

const payments = ref([])
const paymentsLoading = ref(false)
const paymentFilters = reactive({ status: '', payee_type: '', keyword: '' })

const reportLoading = ref(false)
const report = reactive({ by_status: [], by_category: [] })

const detail = reactive({ visible: false, loading: false, claim: null })
const snapshotText = ref('')

const auditDialog = reactive({
  visible: false, saving: false, lines: [],
  action: 'approve', claimId: null,
  form: { action: 'approve', line_id: null, amount: 0, reason: '' }
})
const receiptDialog = reactive({
  visible: false, saving: false, payment: null,
  form: { status: 'paid', payment_reference: '', failure_reason: '' }
})

const STATUS_LABELS = {
  draft: '草稿', submitted: '已提交', pending_approval: '待审批',
  audit_pending: '待审计', approved: '已批准', ready_for_payment: '待付款',
  paid: '已付款', closed: '已关闭', returned: '已退回', rejected: '已拒绝',
  withdrawn: '已撤回', cancelled: '已取消'
}
const PAYMENT_STATUS_LABELS = {
  pending: '待导出', exported: '已导出', paid: '已付款',
  failed: '失败', cancelled: '已取消'
}

const needsLine = computed(() =>
  ['short_pay', 'adjust_amount'].includes(auditDialog.form.action))
const needsAmount = computed(() =>
  ['short_pay', 'adjust_amount'].includes(auditDialog.form.action))

function failText(result, fallback) {
  return errorCopy(result?.businessCode || result?.code, result?.message || fallback)
}

function statusTag(status) {
  if (['paid', 'closed'].includes(status)) return 'success'
  if (['rejected', 'cancelled'].includes(status)) return 'danger'
  if (['returned', 'withdrawn'].includes(status)) return 'info'
  if (['pending_approval', 'audit_pending', 'ready_for_payment'].includes(status)) return 'warning'
  return ''
}

function paymentTag(status) {
  if (status === 'paid') return 'success'
  if (status === 'failed') return 'danger'
  if (status === 'cancelled') return 'info'
  return 'warning'
}

async function loadClaims() {
  loading.value = true
  loadError.value = ''
  try {
    const params = {}
    if (claimFilters.status) params.status = claimFilters.status
    if (claimFilters.keyword) params.keyword = claimFilters.keyword
    if (claimFilters.org_id) params.org_id = claimFilters.org_id
    const result = await expenseApi.listClaims(params)
    if (!result?.success) {
      loadError.value = failText(result, '报销队列加载失败')
      claims.value = []
      return
    }
    claims.value = result.data?.items || []
  } catch (error) {
    loadError.value = error?.message || '报销队列加载失败'
  } finally {
    loading.value = false
  }
}

async function loadPayments() {
  paymentsLoading.value = true
  try {
    const params = {}
    if (paymentFilters.status) params.status = paymentFilters.status
    if (paymentFilters.payee_type) params.payee_type = paymentFilters.payee_type
    if (paymentFilters.keyword) params.keyword = paymentFilters.keyword
    const result = await expenseApi.listPayments(params)
    if (!result?.success) {
      message.error?.(failText(result, '付款指令加载失败'))
      return
    }
    payments.value = result.data?.items || []
  } catch (error) {
    message.error?.(error?.message || '付款指令加载失败')
  } finally {
    paymentsLoading.value = false
  }
}

async function loadReport() {
  reportLoading.value = true
  try {
    const result = await expenseApi.getReportsSummary()
    if (!result?.success) {
      message.error?.(failText(result, '汇总加载失败'))
      return
    }
    report.by_status = result.data?.by_status || []
    report.by_category = result.data?.by_category || []
  } catch (error) {
    message.error?.(error?.message || '汇总加载失败')
  } finally {
    reportLoading.value = false
  }
}

async function refreshActive() {
  if (activeTab.value === 'claims') await loadClaims()
  else if (activeTab.value === 'payments') await loadPayments()
  else await loadReport()
}

watch(activeTab, refreshActive)

async function openDetail(id) {
  detail.visible = true
  detail.loading = true
  detail.claim = null
  snapshotText.value = ''
  try {
    const result = await expenseApi.getClaim(id)
    if (!result?.success) {
      message.error?.(failText(result, '详情加载失败'))
      return
    }
    detail.claim = result.data
    if (detail.claim?.policy_snapshot) {
      snapshotText.value = typeof detail.claim.policy_snapshot === 'string'
        ? detail.claim.policy_snapshot
        : JSON.stringify(detail.claim.policy_snapshot)
    }
  } catch (error) {
    message.error?.(error?.message || '详情加载失败')
  } finally {
    detail.loading = false
  }
}

async function refreshDetail() {
  if (!detail.claim?.id) return
  const result = await expenseApi.getClaim(detail.claim.id)
  if (result?.success) detail.claim = result.data
}

async function approveClaim(row) {
  const result = await expenseApi.approveClaim(row.id, { comment: '同意' })
  if (!result?.success) {
    message.error?.(failText(result, '审批失败'))
    return
  }
  message.success?.('已审批通过')
  await loadClaims()
}

async function returnClaim(row) {
  const result = await expenseApi.returnClaim(row.id, { reason: '请补充票据或说明' })
  if (!result?.success) {
    message.error?.(failText(result, '退回失败'))
    return
  }
  message.success?.('已退回')
  await loadClaims()
}

async function rejectClaim(row) {
  const result = await expenseApi.rejectClaim(row.id, { reason: '不符合费用政策' })
  if (!result?.success) {
    message.error?.(failText(result, '拒绝失败'))
    return
  }
  message.success?.('已拒绝')
  await loadClaims()
}

async function recheckClaim(row) {
  const result = await expenseApi.recheckClaim(row.id)
  if (!result?.success) {
    message.error?.(failText(result, '重检失败'))
    return
  }
  message.success?.('重检完成')
  await loadClaims()
  if (detail.visible && detail.claim?.id === row.id) await refreshDetail()
}

async function aiReview(row) {
  const result = await expenseApi.aiReviewClaim(row.id)
  if (!result?.success) {
    message.error?.(failText(result, 'AI 复核失败'))
    return
  }
  const count = result.data?.ai_suggestions?.length || 0
  message.info?.(`AI 复核完成，生成 ${count} 条建议`)
  await loadClaims()
}

function openAuditDialog(row) {
  auditDialog.claimId = row.id
  auditDialog.lines = row.lines || []
  auditDialog.form.action = 'approve'
  auditDialog.form.line_id = (row.lines || [])[0]?.id || null
  auditDialog.form.amount = 0
  auditDialog.form.reason = ''
  auditDialog.visible = true
  if (!auditDialog.lines.length) {
    expenseApi.getClaim(row.id).then(res => {
      if (res?.success) {
        auditDialog.lines = res.data?.lines || []
        auditDialog.form.line_id = auditDialog.lines[0]?.id || null
      }
    })
  }
}

async function submitAuditAction() {
  auditDialog.saving = true
  try {
    const payload = {
      action: auditDialog.form.action,
      reason: auditDialog.form.reason
    }
    if (needsLine.value) payload.line_id = auditDialog.form.line_id
    if (needsAmount.value) payload.amount = auditDialog.form.amount
    const result = await expenseApi.auditClaimAction(auditDialog.claimId, payload)
    if (!result?.success) {
      message.error?.(failText(result, '审计动作失败'))
      return
    }
    message.success?.('审计动作已执行')
    auditDialog.visible = false
    await loadClaims()
    if (detail.visible && detail.claim?.id === auditDialog.claimId) await refreshDetail()
  } catch (error) {
    message.error?.(error?.message || '审计动作失败')
  } finally {
    auditDialog.saving = false
  }
}

async function resolveFinding(finding, action) {
  const reason = action === 'waive' ? '人工豁免' : '人工确认'
  const result = await expenseApi.resolveFinding(finding.id, { action, reason })
  if (!result?.success) {
    message.error?.(failText(result, '发现处理失败'))
    return
  }
  message.success?.('发现已处理')
  await refreshDetail()
  await loadClaims()
}

async function exportPayment(row) {
  const result = await expenseApi.exportPayment(row.id, {})
  if (!result?.success) {
    message.error?.(failText(result, '导出失败'))
    return
  }
  message.success?.(`已导出批次 ${result.data?.batch_no || ''}`)
  await loadPayments()
}

async function exportBatch() {
  const result = await expenseApi.exportPaymentBatch({})
  if (!result?.success) {
    message.error?.(failText(result, '批量导出失败'))
    return
  }
  message.success?.(`批量导出 ${result.data?.count || 0} 笔`)
  await loadPayments()
}

function openReceiptDialog(row) {
  receiptDialog.payment = row
  receiptDialog.form.status = 'paid'
  receiptDialog.form.payment_reference = ''
  receiptDialog.form.failure_reason = ''
  receiptDialog.visible = true
}

async function submitReceipt() {
  receiptDialog.saving = true
  try {
    const payload = {
      status: receiptDialog.form.status,
      payment_reference: receiptDialog.form.payment_reference
    }
    if (receiptDialog.form.status === 'failed') {
      payload.failure_reason = receiptDialog.form.failure_reason
    }
    const result = await expenseApi.recordPaymentReceipt(
      receiptDialog.payment.id, payload)
    if (!result?.success) {
      message.error?.(failText(result, '回执登记失败'))
      return
    }
    message.success?.('回执已登记')
    receiptDialog.visible = false
    await loadPayments()
  } catch (error) {
    message.error?.(error?.message || '回执登记失败')
  } finally {
    receiptDialog.saving = false
  }
}

onMounted(refreshActive)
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
.snapshot-box {
  padding: 8px 12px;
  background: var(--el-fill-color-light, #f5f7fa);
  border-radius: 4px;
  font-family: monospace;
  font-size: 12px;
  max-height: 140px;
  overflow: auto;
  word-break: break-all;
}
</style>
