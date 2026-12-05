/**
 * 设备运行时只读看板
 *
 * 后端: meta/api/equipment_runtime_api.py
 *   GET /api/v2/equipment-runtime/board?org_id=&from=&to=
 *   GET /api/v2/equipment-runtime/kpi?equipment_id=&from=&to=
 *
 * 口径 formula_version='p1'：后端裁剪区间并计算 MTTR / MTBF / 可用率，
 * 前端不做任何时间或比率推导。
 */
import { apiRoot } from '@/utils/httpClient'

const BASE = '/api/v2/equipment-runtime'

/**
 * @param {{org_id?:number, from?:string, to?:string}} params
 * @returns {Promise<{success:boolean, data?:{items:Array, total:number,
 *   from:string, to:string, formula_version:string}, message?:string}>}
 */
export function fetchEquipmentRuntimeBoard(params = {}) {
  return apiRoot.get(`${BASE}/board`, { params })
}

/**
 * @param {{equipment_id:number, from?:string, to?:string}} params
 */
export function fetchEquipmentRuntimeKpi(params = {}) {
  return apiRoot.get(`${BASE}/kpi`, { params })
}

/**
 * 资源组（产线/工作中心）区间并集可用率（P2 formula_version='p2_group'）。
 *
 * @param {number} groupId
 * @param {{from?:string, to?:string}} params
 */
export function fetchGroupRuntimeKpi(groupId, params = {}) {
  return apiRoot.get(`${BASE}/groups/${groupId}/kpi`, { params })
}

/**
 * 资源组下拉选项（通用 BO 读接口，只取在用的组）。
 */
export function fetchResourceGroupOptions(params = {}) {
  return apiRoot.get('/api/v2/bo/resource_group', {
    params: { page_size: 200, is_active: 1, ordering: 'name', ...params }
  })
}