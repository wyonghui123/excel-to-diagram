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
  downloadPayslipPdf: (id) => apiV1.download(`/self/payslips/${id}/pdf`)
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
