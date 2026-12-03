/**
 * 电子签署 API 封装（唯一出网口）
 *
 * 后端: meta/api/signature_api.py
 *  - GET    /api/v1/signature_requests                 列表（offset/q/scene/origin/多值 status）
 *  - GET    /api/v1/signature_requests/<id>            详情（含 allowed_actions）
 *  - GET    /api/v1/signature_requests/<id>/events     事件时间线
 *  - POST   /api/v1/signature_requests/<id>/<action>   动作（submit/cancel/remind/evidence/rebuild）
 *  - GET    /api/v1/signature/scenes                   场景下拉（profile 派生）
 *  - GET    /api/v1/signature/providers                服务商列表
 *  - GET    /api/v1/signature_documents/<id>/content   文件预览/下载
 *  - GET    /api/v1/signature_evidence/<id>/download   证据包下载
 *
 * 页面只消费后端下发的 allowed_actions / ui-meta，不在此处做状态或权限推导。
 */
import { apiV1 } from '@/utils/httpClient'

const REQUESTS = '/signature_requests'

/** 列表：params 可为 { status: 'a,b' | ['a','b'], scene, origin, q, limit, offset } */
export function listSignatureRequests(params = {}) {
  return apiV1.get(REQUESTS, { params })
}

/** 详情：返回 { request, participants, documents, tasks, allowed_actions } */
export function getSignatureRequest(requestId) {
  return apiV1.get(`${REQUESTS}/${requestId}`)
}

/** 事件时间线：返回 { events: [] } */
export function listSignatureEvents(requestId) {
  return apiV1.get(`${REQUESTS}/${requestId}/events`)
}

/** 签署场景（唯一来源：后端 profile 注册表） */
export function listSignatureScenes() {
  return apiV1.get('/signature/scenes')
}

/** 服务商列表 */
export function listSignatureProviders() {
  return apiV1.get('/signature/providers')
}

/**
 * 执行后端 allowed_actions 下发的动作。
 * @param {number} requestId
 * @param {string} action 动作 id（submit/cancel/remind/evidence/rebuild）
 * @param {object} body   可选参数（如 cancel 的 reason）
 */
export function runSignatureAction(requestId, action, body = {}) {
  return apiV1.post(`${REQUESTS}/${requestId}/${action}`, body)
}

/** 下载文件/证据包（blob） */
export function downloadSignatureDocument(documentId) {
  return apiV1.download(`/signature_documents/${documentId}/content`)
}

export function downloadSignatureEvidence(bundleId) {
  return apiV1.download(`/signature_evidence/${bundleId}/download`)
}