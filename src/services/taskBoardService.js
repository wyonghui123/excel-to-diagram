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
 * @param {{taskKind?:string,status?:string,workAreaId?:number|string,
 *          waveId?:number|string,groupId?:number|string,itemId?:number|string,
 *          page?:number,pageSize?:number}} params
 */
export function fetchTaskBoard({ taskKind, status, workAreaId, waveId,
                                 groupId, itemId, page = 1, pageSize = 50 } = {}) {
  return apiV1.get(`/task-board${_qs({
    task_kind: taskKind, status,
    work_area_id: workAreaId, wave_id: waveId,
    group_id: groupId, item_id: itemId,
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

export default { fetchTaskBoard, normalizeBoardResponse }
