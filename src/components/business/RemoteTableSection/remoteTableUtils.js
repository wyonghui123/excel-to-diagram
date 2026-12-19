/**
 * [OM-UI-P0 2026-12-19] 远程只读分区（remote_table）纯函数工具。
 *
 * YAML 声明（detail.tabs[] / facets[]）：
 *   type: remote_table
 *   endpoint: /api/v1/...（支持 {id} 占位）
 *   query: { demo_id: '{id}' }              # 固定参数，占位符取 objectId / 父行数据
 *   params_from_context: { as_of: as_of }   # 视图上下文注入（仅 as_of/include_history）
 *   row_key: id
 *   columns: [{ field, label, width?, align?, type? }]
 *   empty_text: 暂无数据
 */
import { buildParamsFromContext } from '@/utils/viewContextParams'

export function normalizeColumns(columns) {
  if (!Array.isArray(columns)) return []
  return columns
    .filter((col) => col && typeof col === 'object' && col.field)
    .map((col) => ({
      field: String(col.field),
      label: String(col.label || col.field),
      width: col.width,
      minWidth: col.min_width || col.minWidth,
      align: col.align || 'left',
      type: col.type || 'text'
    }))
}

function interpolateToken(value, objectId, parentData) {
  if (typeof value !== 'string') return value
  return value.replace(/\{([^}]+)\}/g, (match, token) => {
    if (token === 'id') return objectId === undefined || objectId === null ? '' : String(objectId)
    const replaced = parentData?.[token]
    return replaced === undefined || replaced === null ? '' : String(replaced)
  })
}

export function interpolateValues(params, objectId, parentData) {
  const result = {}
  for (const [key, value] of Object.entries(params || {})) {
    result[key] = interpolateToken(value, objectId, parentData)
  }
  return result
}

export function buildRemoteTableRequest({ endpoint, query, paramsFromContext, objectId, parentData, viewContext }) {
  const path = interpolateToken(String(endpoint || ''), objectId, parentData)
  const params = {
    ...interpolateValues(query || {}, objectId, parentData),
    ...buildParamsFromContext(paramsFromContext, viewContext)
  }
  return { endpoint: path, params }
}

export function extractRemoteRows(result) {
  const payload = result?.data !== undefined ? result.data : result
  if (Array.isArray(payload)) return { rows: payload, total: payload.length }
  if (!payload || typeof payload !== 'object') return { rows: [], total: 0 }
  const rows = payload.items || payload.rows || payload.records || payload.list || []
  const list = Array.isArray(rows) ? rows : []
  return {
    rows: list,
    total: typeof payload.total === 'number' ? payload.total : list.length
  }
}

export function formatRemoteCell(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'object') {
    if (Array.isArray(value)) return value.map(formatRemoteCell).join('、')
    return JSON.stringify(value)
  }
  return String(value)
}
