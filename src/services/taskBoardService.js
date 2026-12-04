/**
 * taskBoardService - 作业层任务看板（/api/v1/task-board 只读聚合）
 *
 * 单一事实口径（spec-wms-task-board-ui §8）：
 *   - 物理事实列（qty_planned / from_to_location / stock_status）= warehouse_task
 *     选择快照（W-06），只读、不参与对账。
 *   - 已确认量 / 当前余额不从此视图读，走 inventory_transaction / inventory_balance。
 *
 * @module services/taskBoardService
 */

import { apiV1 } from '@/utils/httpClient'

function _qs(params) {
  const sp = new URLSearchParams()
  Object.entries(params || {}).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') sp.append(k, String(v))
  })
  const s = sp.toString()
  return s ? `?${s}` : ''
}

/**
 * 作业层任务看板（只读聚合，行级可见性由服务端裁决）。
 *
 * scope（移动端三视图，服务端派生）：
 *   pool（可抢池）/ mine（我的进行中）/ exceptions（待人工处理）
 * sort：priority（默认）/ due / location；非法值服务端回落 priority。
 *
 * @param {{taskKind?:string,taskKinds?:string[],mobile?:boolean,status?:string,
 *          workAreaId?:number|string,
 *          waveId?:number|string,groupId?:number|string,itemId?:number|string,
 *          scope?:'pool'|'mine'|'exceptions',sort?:'priority'|'due'|'location',
 *          page?:number,pageSize?:number}} params
 */
export function fetchTaskBoard({ taskKind, taskKinds, mobile, status, workAreaId,
                                 waveId, groupId, itemId, scope, sort,
                                 page = 1, pageSize = 50 } = {}) {
  return apiV1.get(`/task-board${_qs({
    task_kind: taskKind,
    task_kinds: Array.isArray(taskKinds) && taskKinds.length ? taskKinds.join(',') : undefined,
    mobile: mobile ? 1 : undefined,
    status,
    work_area_id: workAreaId, wave_id: waveId,
    group_id: groupId, item_id: itemId,
    scope, sort,
    page, page_size: pageSize
  })}`)
}

/** 归一响应（失败/空兜底空结构，不抛）。 */
export function normalizeBoardResponse(res) {
  const empty = { items: [], total: 0, page: 1, pageSize: 50 }
  if (!res || res.success !== true || !res.data) return empty
  const d = res.data
  return {
    items: Array.isArray(d.items) ? d.items : [],
    total: typeof d.total === 'number' ? d.total : 0,
    page: d.page || 1,
    pageSize: d.page_size || 50
  }
}

/**
 * 确认一次作业执行（服务端按 task_kind_profile 分流报工 / 通用确认）。
 * 幂等：payload.client_token 由调用方生成并持久化，重试复用原 token。
 * @param {string} taskId
 * @param {{client_token:string, lines:Array, exception?:object,
 *          measurements?:Array, transaction_date?:string}} payload
 */
export function confirmTask(taskId, payload) {
  return apiV1.post(`/tasks/${encodeURIComponent(taskId)}/confirm`, payload)
}

/**
 * 冲销单条采集读数（反向行是权威，0 库存事务）。
 * @param {string} taskId
 * @param {number|string} recordId
 * @param {{reason?:string}} payload
 */
export function reverseMeasurement(taskId, recordId, payload) {
  return apiV1.post(
    `/tasks/${encodeURIComponent(taskId)}/measurements/${encodeURIComponent(recordId)}/reverse`,
    payload || {}
  )
}

/**
 * 升级已落库的 open 异常为案（重复调用复用同案）。
 * @param {string} taskId
 * @param {number|string} exceptionId
 * @param {{case_id?:number|string, reason?:string}} payload
 */
export function escalateException(taskId, exceptionId, payload) {
  return apiV1.post(
    `/tasks/${encodeURIComponent(taskId)}/exceptions/${encodeURIComponent(exceptionId)}/escalate`,
    payload || {}
  )
}

/**
 * 移动端作业详情（`GET /tasks/<id>/work`）。
 * 返回 { task, work, scan_targets, exceptions, capabilities }，键名以后端为准。
 * @param {string} taskId
 */
export function fetchWorkDetail(taskId) {
  return apiV1.get(`/tasks/${encodeURIComponent(taskId)}/work`)
}

/**
 * 上报作业异常（`POST /tasks/<id>/exceptions`）：任务转 blocked 待人工处理。
 * 幂等：payload.client_token 由 store 持久化，重试复用。
 * @param {string} taskId
 * @param {{client_token:string,type:string,reason_code?:string,
 *          note?:string,attachment_ref?:string}} payload
 */
export function reportTaskException(taskId, payload) {
  return apiV1.post(
    `/tasks/${encodeURIComponent(taskId)}/exceptions`,
    payload
  )
}

export default {
  fetchTaskBoard, normalizeBoardResponse,
  confirmTask, reverseMeasurement, escalateException,
  fetchWorkDetail, reportTaskException
}
