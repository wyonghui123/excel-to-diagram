/**
 * API 工具函数（精简版）
 *
 * 废弃的 apiGet/apiPost/apiPut/apiDelete/apiPatch/apiGetV2/apiPostV2/apiPutV2/apiDeleteV2 已移除。
 * 请使用 httpClient 命名空间:
 *   import { apiV1, apiV2 } from '@/utils/httpClient'
 *   apiV1.get('/users')
 *   apiV2.post('/action/login', { username, password })
 */

import { setOnUnauthorized as httpClientSetOnUnauthorized, apiV1 } from '@/utils/httpClient'

export const API_BASE = '/api/v1'
export const API_BASE_V2 = '/api/v2'

/**
 * 员工自助门户（P0）7 个端点
 * 依据: docs/specs/spec-hcm-employee-self-service-portal-2026-12-09.md §5
 */
export const selfServiceApi = {
  listCatalog: () => apiV1.get('/self/catalog'),
  getProfile: () => apiV1.get('/self/profile'),
  createRequest: (payload) => apiV1.post('/self/requests', payload),
  listRequests: (params = {}) => apiV1.get('/self/requests', { params }),
  getRequest: (id) => apiV1.get(`/self/requests/${id}`),
  cancelRequest: (id) => apiV1.post(`/self/requests/${id}/cancel`),
  listQualifications: () => apiV1.get('/self/qualifications'),
  downloadDocument: (id, documentId) =>
    apiV1.download(`/self/requests/${id}/documents/${documentId}/download`),
  // 员工福利自助（B5 P0）：可参保计划 / 我的参保 / 家属挂接
  listBenefitPlans: (params = {}) => apiV1.get('/self/benefits/plans', { params }),
  listBenefitEnrollments: () => apiV1.get('/self/benefits/enrollments'),
  createBenefitEnrollment: (payload) =>
    apiV1.post('/self/benefits/enrollments', payload),
  submitBenefitEnrollment: (id) =>
    apiV1.post(`/self/benefits/enrollments/${id}/submit`),
  cancelBenefitEnrollment: (id, reason) =>
    apiV1.post(`/self/benefits/enrollments/${id}/cancel`, { reason }),
  waiveBenefitEnrollment: (id, reason) =>
    apiV1.post(`/self/benefits/enrollments/${id}/waive`, { reason }),
  listBenefitDependents: () => apiV1.get('/self/benefits/dependents'),
  addBenefitDependent: (enrollmentId, dependentId) =>
    apiV1.post(`/self/benefits/enrollments/${enrollmentId}/dependents`,
      { dependent_id: dependentId }),
  removeBenefitDependent: (enrollmentId, dependentId) =>
    apiV1.delete(`/self/benefits/enrollments/${enrollmentId}/dependents/${dependentId}`),
  // 我的工资条（B6 P1）：已发布批次投影，未发布/他人 id 统一 404
  listPayslips: (params = {}) => apiV1.get('/self/payslips', { params }),
  getPayslip: (id) => apiV1.get(`/self/payslips/${id}`),
  downloadPayslipPdf: (id) => apiV1.download(`/self/payslips/${id}/pdf`),
  // 我的目标 / 我的绩效 / 我的反馈（B3 自助）：服务端按登录员工强制归属本人
  listMyGoals: (params = {}) => apiV1.get('/self/goals', { params }),
  createMyGoal: (payload) => apiV1.post('/self/goals', payload),
  updateMyGoal: (id, payload) => apiV1.patch(`/self/goals/${id}`, payload),
  updateMyGoalProgress: (id, payload) => apiV1.post(`/self/goals/${id}/progress`, payload),
  publishMyGoal: (id) => apiV1.post(`/self/goals/${id}/publish`),
  listMyPerformance: () => apiV1.get('/self/performance'),
  getMyPerformance: (id) => apiV1.get(`/self/performance/${id}`),
  submitMySelfEval: (id, ratings) => apiV1.post(`/self/performance/${id}/self-eval`, { ratings }),
  acknowledgeMyPerformance: (id) => apiV1.post(`/self/performance/${id}/acknowledge`),
  listMyFeedbacks: () => apiV1.get('/self/feedbacks'),
  createMyAnytimeFeedback: (payload) => apiV1.post('/self/feedbacks/anytime', payload),
  requestMyFeedback: (payload) => apiV1.post('/self/feedbacks/request', payload),
  submitMyFeedback: (id, body) => apiV1.post(`/self/feedbacks/${id}/submit`, { body }),
  declineMyFeedback: (id, reason) => apiV1.post(`/self/feedbacks/${id}/decline`, { reason }),
  // 我的技能（HCM 技能与能力域）：本人持有 / 证据 / 核验提交 / 差距
  listMySkills: () => apiV1.get('/self/skills'),
  declareMySkill: (payload) => apiV1.post('/self/skills', payload),
  updateMySkill: (id, payload) => apiV1.patch(`/self/skills/${id}`, payload),
  withdrawMySkill: (id) => apiV1.delete(`/self/skills/${id}`),
  addMySkillEvidence: (id, payload) => apiV1.post(`/self/skills/${id}/evidences`, payload),
  submitMySkill: (id) => apiV1.post(`/self/skills/${id}/submit`),
  getMySkillGaps: (params = {}) => apiV1.get('/self/skills/gaps', { params }),
  searchMySkillOptions: (params = {}) => apiV1.get('/self/skills/options', { params }),
  // 我的报销（财务费控 P0）：本人建单/明细/分摊/提交/撤回/票据/助手只读
  listExpenseOptions: () => apiV1.get('/self/expenses/options'),
  listMyExpenses: (params = {}) => apiV1.get('/self/expenses', { params }),
  createMyExpense: (payload) => apiV1.post('/self/expenses', payload),
  getMyExpense: (id) => apiV1.get(`/self/expenses/${id}`),
  updateMyExpense: (id, payload) => apiV1.patch(`/self/expenses/${id}`, payload),
  deleteMyExpense: (id) => apiV1.delete(`/self/expenses/${id}`),
  addMyExpenseLine: (id, payload) =>
    apiV1.post(`/self/expenses/${id}/lines`, payload),
  updateMyExpenseLine: (id, lineId, payload) =>
    apiV1.patch(`/self/expenses/${id}/lines/${lineId}`, payload),
  deleteMyExpenseLine: (id, lineId) =>
    apiV1.delete(`/self/expenses/${id}/lines/${lineId}`),
  saveMyExpenseAllocation: (id, lineId, allocations) =>
    apiV1.put(`/self/expenses/${id}/lines/${lineId}/allocation`, { allocations }),
  submitMyExpense: (id) => apiV1.post(`/self/expenses/${id}/submit`),
  withdrawMyExpense: (id, reason) =>
    apiV1.post(`/self/expenses/${id}/withdraw`, { reason }),
  bindMyExpenseReceipt: (id, payload) =>
    apiV1.post(`/self/expenses/${id}/receipts`, payload),
  createMyExpenseDraft: (payload) => apiV1.post('/self/expenses/drafts', payload),
  askExpenseAssistant: (question) =>
    apiV1.post('/self/expenses/assistant/query', { question }),
  listMyExpensePolicies: (params = {}) => apiV1.get('/self/expenses/policies', { params }),
  // 财务费控 P1：事前申请 / 现金预支 / 预支核销 / 预算摘要 / OCR 建议
  listMyExpenseRequests: (params = {}) =>
    apiV1.get('/self/expense-requests', { params }),
  createMyExpenseRequest: (payload) => apiV1.post('/self/expense-requests', payload),
  updateMyExpenseRequest: (id, payload) =>
    apiV1.patch(`/self/expense-requests/${id}`, payload),
  submitMyExpenseRequest: (id) => apiV1.post(`/self/expense-requests/${id}/submit`),
  withdrawMyExpenseRequest: (id, reason) =>
    apiV1.post(`/self/expense-requests/${id}/withdraw`, { reason }),
  listMyExpenseAdvances: (params = {}) =>
    apiV1.get('/self/expense-advances', { params }),
  createMyExpenseAdvance: (payload) => apiV1.post('/self/expense-advances', payload),
  updateMyExpenseAdvance: (id, payload) =>
    apiV1.patch(`/self/expense-advances/${id}`, payload),
  submitMyExpenseAdvance: (id) => apiV1.post(`/self/expense-advances/${id}/submit`),
  cancelMyExpenseAdvance: (id, reason) =>
    apiV1.post(`/self/expense-advances/${id}/cancel`, { reason }),
  applyMyExpenseAdvance: (claimId, payload) =>
    apiV1.post(`/self/expenses/${claimId}/advance-applications`, payload),
  getMyBudgetSummary: (params = {}) =>
    apiV1.get('/self/expenses/budgets/summary', { params }),
  getMyOcrSuggestions: (attachmentId) =>
    apiV1.get(`/self/expenses/attachments/${attachmentId}/ocr-suggestions`)
}

/**
 * 财务费控管理端（财务费控 P0）：/api/v1/expenses/*
 * 所有写操作权限由后端 canonical 权限码校验。
 */
export const expenseApi = {
  listCategories: (params = {}) => apiV1.get('/expenses/categories', { params }),
  createCategory: (payload) => apiV1.post('/expenses/categories', payload),
  updateCategory: (id, payload) => apiV1.patch(`/expenses/categories/${id}`, payload),
  deleteCategory: (id) => apiV1.delete(`/expenses/categories/${id}`),
  listPolicies: (params = {}) => apiV1.get('/expenses/policies', { params }),
  getPolicy: (id) => apiV1.get(`/expenses/policies/${id}`),
  createPolicy: (payload) => apiV1.post('/expenses/policies', payload),
  updatePolicy: (id, payload) => apiV1.patch(`/expenses/policies/${id}`, payload),
  deletePolicy: (id) => apiV1.delete(`/expenses/policies/${id}`),
  activatePolicy: (id) => apiV1.post(`/expenses/policies/${id}/activate`),
  retirePolicy: (id) => apiV1.post(`/expenses/policies/${id}/retire`),
  listPolicyRules: (policyId) => apiV1.get(`/expenses/policies/${policyId}/rules`),
  createPolicyRule: (policyId, payload) =>
    apiV1.post(`/expenses/policies/${policyId}/rules`, payload),
  updatePolicyRule: (policyId, ruleId, payload) =>
    apiV1.patch(`/expenses/policies/${policyId}/rules/${ruleId}`, payload),
  deletePolicyRule: (policyId, ruleId) =>
    apiV1.delete(`/expenses/policies/${policyId}/rules/${ruleId}`),
  listClaims: (params = {}) => apiV1.get('/expenses/claims', { params }),
  getClaim: (id) => apiV1.get(`/expenses/claims/${id}`),
  getClaimPolicySnapshot: (id) => apiV1.get(`/expenses/claims/${id}/policy-snapshot`),
  approveClaim: (id, payload = {}) =>
    apiV1.post(`/expenses/claims/${id}/approve`, payload),
  returnClaim: (id, payload = {}) =>
    apiV1.post(`/expenses/claims/${id}/return`, payload),
  rejectClaim: (id, payload = {}) =>
    apiV1.post(`/expenses/claims/${id}/reject`, payload),
  auditClaimAction: (id, payload) =>
    apiV1.post(`/expenses/claims/${id}/audit-actions`, payload),
  recheckClaim: (id) => apiV1.post(`/expenses/claims/${id}/recheck`),
  aiReviewClaim: (id) => apiV1.post(`/expenses/claims/${id}/ai-review`),
  listFindings: (params = {}) => apiV1.get('/expenses/findings', { params }),
  resolveFinding: (id, payload) =>
    apiV1.post(`/expenses/findings/${id}/resolve`, payload),
  listPayments: (params = {}) => apiV1.get('/expenses/payments', { params }),
  exportPayment: (id, payload = {}) =>
    apiV1.post(`/expenses/payments/${id}/export`, payload),
  recordPaymentReceipt: (id, payload) =>
    apiV1.post(`/expenses/payments/${id}/receipt`, payload),
  exportPaymentBatch: (payload) => apiV1.post('/expenses/payments/export-batch', payload),
  getReportsSummary: (params = {}) => apiV1.get('/expenses/reports/summary', { params }),
  getTeamReport: (params = {}) => apiV1.get('/expenses/reports/team', { params }),
  previewClaimAutomation: (id) =>
    apiV1.post(`/expenses/claims/${id}/automation/preview`),
  // 财务费控 P1：事前申请 / 现金预支 / 预支核销
  listRequests: (params = {}) => apiV1.get('/expenses/requests', { params }),
  getRequest: (id) => apiV1.get(`/expenses/requests/${id}`),
  createRequest: (payload) => apiV1.post('/expenses/requests', payload),
  updateRequest: (id, payload) => apiV1.patch(`/expenses/requests/${id}`, payload),
  approveRequest: (id, payload = {}) =>
    apiV1.post(`/expenses/requests/${id}/approve`, payload),
  rejectRequest: (id, payload = {}) =>
    apiV1.post(`/expenses/requests/${id}/reject`, payload),
  withdrawRequest: (id, payload = {}) =>
    apiV1.post(`/expenses/requests/${id}/withdraw`, payload),
  closeRequest: (id) => apiV1.post(`/expenses/requests/${id}/close`),
  listAdvances: (params = {}) => apiV1.get('/expenses/advances', { params }),
  getAdvance: (id) => apiV1.get(`/expenses/advances/${id}`),
  createAdvance: (payload) => apiV1.post('/expenses/advances', payload),
  updateAdvance: (id, payload) => apiV1.patch(`/expenses/advances/${id}`, payload),
  approveAdvance: (id, payload = {}) =>
    apiV1.post(`/expenses/advances/${id}/approve`, payload),
  rejectAdvance: (id, payload = {}) =>
    apiV1.post(`/expenses/advances/${id}/reject`, payload),
  payAdvance: (id, payload = {}) => apiV1.post(`/expenses/advances/${id}/pay`, payload),
  cancelAdvance: (id, payload = {}) =>
    apiV1.post(`/expenses/advances/${id}/cancel`, payload),
  listAdvanceApplications: (params = {}) =>
    apiV1.get('/expenses/advance-applications', { params }),
  applyAdvanceApplication: (payload) =>
    apiV1.post('/expenses/advance-applications', payload),
  reverseAdvanceApplication: (id, payload = {}) =>
    apiV1.post(`/expenses/advance-applications/${id}/reverse`, payload),
  // 财务费控 P1：公司卡 / 卡流水
  listCards: (params = {}) => apiV1.get('/expenses/cards', { params }),
  getCard: (id) => apiV1.get(`/expenses/cards/${id}`),
  createCard: (payload) => apiV1.post('/expenses/cards', payload),
  updateCard: (id, payload) => apiV1.patch(`/expenses/cards/${id}`, payload),
  deleteCard: (id) => apiV1.delete(`/expenses/cards/${id}`),
  listCardTransactions: (params = {}) =>
    apiV1.get('/expenses/card-transactions', { params }),
  importCardTransactions: (payload) =>
    apiV1.post('/expenses/card-transactions/import', payload),
  matchCardTransaction: (id, payload) =>
    apiV1.post(`/expenses/card-transactions/${id}/match`, payload),
  // 财务费控 P1：费用预算（用量由后端动态派生）
  listBudgets: (params = {}) => apiV1.get('/expenses/budgets', { params }),
  getBudget: (id) => apiV1.get(`/expenses/budgets/${id}`),
  createBudget: (payload) => apiV1.post('/expenses/budgets', payload),
  updateBudget: (id, payload) => apiV1.patch(`/expenses/budgets/${id}`, payload),
  deleteBudget: (id) => apiV1.delete(`/expenses/budgets/${id}`),
  getBudgetUsage: (id, params = {}) =>
    apiV1.get(`/expenses/budgets/${id}/usage`, { params }),
  closeBudget: (id) => apiV1.post(`/expenses/budgets/${id}/close`),
  // 财务费控 P1：票据查验 / AI 政策草稿
  listDocumentVerifications: (params = {}) =>
    apiV1.get('/expenses/document-verifications', { params }),
  createDocumentVerification: (payload) =>
    apiV1.post('/expenses/document-verifications', payload),
  draftPolicyWithAi: (payload) => apiV1.post('/expenses/policies/ai-draft', payload)
}

/**
 * [Skills 2026-12-17] 技能核验与治理（/api/v1/skills/*）
 * 权限由后端校验（skill:verify / skill:manage / skill:read）。
 */
export const skillApi = {
  listVerifications: (params = {}) => apiV1.get('/skills/verifications', { params }),
  acceptEvidence: (id, payload = {}) => apiV1.post(`/skills/evidences/${id}/accept`, payload),
  rejectEvidence: (id, payload = {}) => apiV1.post(`/skills/evidences/${id}/reject`, payload),
  verifyPersonSkill: (id, payload = {}) => apiV1.post(`/skills/person-skills/${id}/verify`, payload),
  rejectPersonSkill: (id, payload = {}) => apiV1.post(`/skills/person-skills/${id}/reject`, payload),
  adjustLevel: (id, payload = {}) => apiV1.post(`/skills/person-skills/${id}/adjust-level`, payload),
  refreshStatus: (payload = {}) => apiV1.post('/skills/refresh-status', payload),
  mergeSkill: (id, payload = {}) => apiV1.post(`/skills/${id}/merge`, payload),
  retireSkill: (id, payload = {}) => apiV1.post(`/skills/${id}/retire`, payload),
  addRelation: (id, payload = {}) => apiV1.post(`/skills/${id}/relations`, payload),
  deleteRelation: (id) => apiV1.delete(`/skills/relations/${id}`),
  addAlias: (id, payload = {}) => apiV1.post(`/skills/${id}/aliases`, payload),
  deleteAlias: (id) => apiV1.delete(`/skills/aliases/${id}`),
  setProficiencyLevels: (id, payload = {}) => apiV1.put(`/skills/${id}/proficiency-levels`, payload),
  matchSkills: (params = {}) => apiV1.get('/skills/match', { params }),
  getSkillGaps: (params = {}) => apiV1.get('/skills/gaps', { params }),
  getTeamOverview: (params = {}) => apiV1.get('/skills/team-overview', { params }),
  listExternalMappings: (id) => apiV1.get(`/skills/${id}/external-mappings`),
  addExternalMapping: (id, payload = {}) => apiV1.post(`/skills/${id}/external-mappings`, payload),
  deleteExternalMapping: (id) => apiV1.delete(`/skills/external-mappings/${id}`)
}

/**
 * [B6-T7 2026-12-15] 通用员工帮助中心（/api/v1/self/help/*）
 * 可建单类型 / 分类 / 反馈原因均由服务端配置下发，前端不写死域或分类。
 */
export const selfHelpApi = {
  getTypes: () => apiV1.get('/self/help/types'),
  listArticles: (params = {}) => apiV1.get('/self/help/articles', { params }),
  getArticle: (id) => apiV1.get(`/self/help/articles/${id}`),
  submitArticleFeedback: (id, payload) =>
    apiV1.post(`/self/help/articles/${id}/feedback`, payload),
  createCase: (payload) => apiV1.post('/self/help/cases', payload),
  listCases: (params = {}) => apiV1.get('/self/help/cases', { params }),
  getCase: (id) => apiV1.get(`/self/help/cases/${id}`),
  postMessage: (id, payload) =>
    apiV1.post(`/self/help/cases/${id}/messages`, payload),
  closeCase: (id, payload = {}) =>
    apiV1.post(`/self/help/cases/${id}/close`, payload),
  reopenCase: (id, payload = {}) =>
    apiV1.post(`/self/help/cases/${id}/reopen`, payload),
  submitCsat: (id, payload) =>
    apiV1.post(`/self/help/cases/${id}/csat`, payload)
}

/**
 * [B6-T6/T8 2026-12-15] 服务台工作台代理侧辅助接口
 * 消息时间线 / 知识文章反馈面板；权限由后端接口校验。
 */
export const helpdeskApi = {
  listMessages: (caseId) =>
    apiV1.get(`/helpdesk/cases/${caseId}/messages`),
  postMessage: (caseId, payload) =>
    apiV1.post(`/helpdesk/cases/${caseId}/messages`, payload),
  getArticleFeedback: (articleId) =>
    apiV1.get(`/kb/articles/${articleId}/feedback`)
}

/**
 * 公开文书核验（无需登录，零 PII）
 * 依据: P1 规格 §6 / GET /api/v1/public/documents/verify/<code>
 */
export const publicVerifyApi = {
  verifyDocument: (code) =>
    apiV1.get(`/public/documents/verify/${encodeURIComponent(code)}`)
}

export function setOnUnauthorized(callback) {
  // 同步到 httpClient
  httpClientSetOnUnauthorized(callback)
}

export function getHeaders(authStore) {
  return {
    'Content-Type': 'application/json',
    ...authStore.getAuthHeaders()
  }
}
