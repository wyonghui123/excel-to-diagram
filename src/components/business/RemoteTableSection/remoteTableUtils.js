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
  const candidate = payload.items ?? payload.rows ?? payload.records ?? payload.list
  if (Array.isArray(candidate)) {
    return {
      rows: candidate,
      total: typeof payload.total === 'number' ? payload.total : candidate.length
    }
  }
  // 单对象聚合响应（如 summary）：包装为单行，列声明决定展示哪些键
  if (payload && typeof payload === 'object' && Object.keys(payload).length) {
    return { rows: [payload], total: 1 }
  }
  return { rows: [], total: 0 }
}

export function formatRemoteCell(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'object') {
    if (Array.isArray(value)) return value.map(formatRemoteCell).join('、')
    if (value.assignee_name) return String(value.assignee_name)
    if (value.name) return String(value.name)
    if (value.label) return String(value.label)
    return JSON.stringify(value)
  }
  return String(value)
}

/**
 * [OM-UI-P2 2026-12-19] 通用 remote_table 行/区动作声明归一化。
 * 声明形状复用 detailAction 的 input_fields/confirm_message/visible_when，可额外声明：
 *   scope: row（默认，按行动作）| section（表格上方按钮）
 *   params: { 参数名: '{row字段}' | '{id}' } 固定入参（值模板解析）
 */
export function normalizeRemoteActions(actions) {
  if (!Array.isArray(actions)) return []
  return actions
    .filter((item) => item && typeof item === 'object' && item.action)
    .map((item) => ({
      key: String(item.key || item.id || item.action),
      action: String(item.action),
      label: String(item.label || item.key || item.action),
      variant: item.variant || item.type || 'primary',
      permission: item.permission || '',
      scope: item.scope === 'section' ? 'section' : 'row',
      visibleWhen: item.visible_when || item.visibleWhen || null,
      confirmMessage: item.confirm_message || item.confirmMessage || '',
      inputFields: Array.isArray(item.input_fields)
        ? item.input_fields
        : (Array.isArray(item.inputFields) ? item.inputFields : []),
      params: item.params && typeof item.params === 'object' ? item.params : {}
    }))
}

export function resolveActionParams(params, { row, objectId, parentData } = {}) {
  const result = {}
  const rowData = row || {}
  const parent = parentData || {}
  const resolveTokenRaw = (token) => {
    // 行字段优先；无行上下文时 {id} 回落父对象 ID（section 级动作）
    if (Object.prototype.hasOwnProperty.call(rowData, token)
        && rowData[token] !== undefined && rowData[token] !== null) {
      return rowData[token]
    }
    if (token === 'id') return objectId === undefined || objectId === null ? '' : objectId
    if (parent[token] !== undefined && parent[token] !== null) return parent[token]
    return ''
  }
  for (const [key, value] of Object.entries(params || {})) {
    if (typeof value !== 'string') {
      result[key] = value
      continue
    }
    // [OM-UI-P2 修复] 整个值就是单个占位符时保留原值类型（如 org_id: "{id}" 保持数字），
    //   避免 service 动作 arg_map 收到字符串导致 int 校验失败；混合文本按字符串插值。
    const pure = value.match(/^\{([^}]+)\}$/)
    if (pure) {
      result[key] = resolveTokenRaw(pure[1])
    } else {
      result[key] = value.replace(/\{([^}]+)\}/g, (match, token) => String(resolveTokenRaw(token)))
    }
  }
  return result
}
