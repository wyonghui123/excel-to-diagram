/**
 * extractionService - 平台级文档抽取 API 封装
 *
 * 后端：meta/api/extraction_api.py（/api/v1/extractions*、/attachments/<id>/extractions）
 * 契约：所有函数返回 httpClient 结果对象 { success, data, message, code, businessCode, traceId }
 */
import { apiV1 } from '@/utils/httpClient'

/** 触发抽取（幂等：已有活跃任务返回 200，新入队返回 201） */
export function enqueueExtraction(attachmentId, { force = false } = {}) {
  return apiV1.post(`/attachments/${attachmentId}/extractions`, { force: force ? 1 : 0 })
}

/** 某附件下的抽取记录列表 */
export function listExtractions(attachmentId) {
  return apiV1.get(`/attachments/${attachmentId}/extractions`)
}

/** 抽取详情（含实时预检 precheck；非 succeeded 时 precheck 为 null） */
export function getExtraction(extractionId) {
  return apiV1.get(`/extractions/${extractionId}`)
}

/** 字段列表（头字段 line_no=0，行字段 line_no>=1） */
export function listExtractionFields(extractionId) {
  return apiV1.get(`/extractions/${extractionId}/fields`)
}

/** 人工修正单个字段（修正后清空歧义标记） */
export function patchExtractionField(extractionId, fieldId, { fieldValue } = {}) {
  return apiV1.patch(`/extractions/${extractionId}/fields/${fieldId}`, {
    field_value: fieldValue,
  })
}

/** 取消排队中的抽取 */
export function cancelExtraction(extractionId) {
  return apiV1.post(`/extractions/${extractionId}/cancel`)
}

/** 登记单条查验结果（同 invoice_identity 会 fan-out） */
export function recordVerification(extractionId, { verifyStatus, verifyResult } = {}) {
  return apiV1.post(`/extractions/${extractionId}/verification`, {
    verify_status: verifyStatus,
    verify_result: verifyResult,
  })
}

/** 批量导入查验结果 */
export function importVerification(rows) {
  return apiV1.post('/extractions/verification/import', { rows })
}

/** 预检通过后建 vendor_invoice 草稿（幂等） */
export function createDraft(extractionId) {
  return apiV1.post(`/extractions/${extractionId}/draft`)
}

export default {
  enqueueExtraction,
  listExtractions,
  getExtraction,
  listExtractionFields,
  patchExtractionField,
  cancelExtraction,
  recordVerification,
  importVerification,
  createDraft,
}