/**
 * [OM-UI-P0 2026-12-19] RemoteHierarchyTree 纯函数工具（无 Vue 依赖，便于单测）。
 *
 * 服务端树契约（通用协议，无领域字面量）：
 *   GET/POST tree_endpoint → { success, data: { nodes: Node[], source_mode?, version_id?, ... } }
 *   Node = { id, label?, name?, code?, node_type?, badges?, children?: Node[] }
 *   source_mode 取值仅作展示徽标：new → 发布版本 / legacy → 兼容投影 / mixed → 混合来源
 */

export const SOURCE_MODE_LABELS = Object.freeze({
  new: '发布版本',
  legacy: '兼容投影',
  mixed: '混合来源'
})

export function camelizeKey(value) {
  return String(value || '').replace(/_(\w)/g, (_, c) => c.toUpperCase())
}

export function pascalizeKey(value) {
  const camel = camelizeKey(value)
  return camel.charAt(0).toUpperCase() + camel.slice(1)
}

/**
 * 归一化服务端节点：支持嵌套 children 与扁平 parent 字段两种返回。
 */
export function normalizeTreeNodes(items, options = {}) {
  const nodeIdField = options.nodeIdField || 'id'
  const parentField = options.parentField || 'parent_id'
  const labelField = options.labelField || 'name'
  const codeField = options.codeField || 'code'
  const rawList = Array.isArray(items) ? items : []

  function normalizeOne(raw) {
    if (!raw || typeof raw !== 'object') return null
    const rawId = raw[nodeIdField] !== undefined ? raw[nodeIdField] : raw.id
    if (rawId === undefined || rawId === null || rawId === '') return null
    const node = {
      ...raw,
      id: rawId,
      originalId: rawId,
      label: raw[labelField] ?? raw.label ?? raw.name ?? String(rawId),
      code: raw[codeField] ?? raw.code ?? ''
    }
    if (Array.isArray(raw.children)) {
      node.children = raw.children.map(normalizeOne).filter(Boolean)
    }
    return node
  }

  const hasNested = rawList.some((raw) => raw && Array.isArray(raw.children) && raw.children.length)
  if (hasNested) {
    return rawList.map(normalizeOne).filter(Boolean)
  }

  const byId = new Map()
  rawList.forEach((raw) => {
    const node = normalizeOne(raw)
    if (!node) return
    byId.set(String(node.originalId), node)
  })
  const roots = []
  byId.forEach((node) => {
    const parentRaw = rawList.find((raw) => String(
      raw[nodeIdField] !== undefined ? raw[nodeIdField] : raw.id) === String(node.originalId))
    const parentId = parentRaw ? parentRaw[parentField] : undefined
    const parent = parentId != null ? byId.get(String(parentId)) : null
    if (parent && String(parent.id) !== String(node.id)) {
      parent.children = parent.children || []
      parent.children.push(node)
    } else {
      roots.push(node)
    }
  })
  return roots
}

export function collectAllKeys(nodes, acc = []) {
  for (const n of nodes || []) {
    acc.push(n.id)
    if (n.children?.length) collectAllKeys(n.children, acc)
  }
  return acc
}

export function collectDescendantIds(node, acc = []) {
  for (const child of node?.children || []) {
    acc.push(child.originalId ?? child.id)
    collectDescendantIds(child, acc)
  }
  return acc
}

export function collectExpandableKeys(nodes, selectedKeys) {
  const selected = new Set((selectedKeys || []).map(String))
  const keys = []
  ;(function walk(list) {
    for (const n of list || []) {
      if (n.children?.length && selected.has(String(n.id))) keys.push(n.id)
      if (n.children?.length) walk(n.children)
    }
  })(nodes)
  return keys
}

/** 旧 scope-change 事件形状：MOMP scopeAdapter 读取动态键 + 统一键 */
export function buildScopePayload(scopeKey, selected, effective) {
  const payload = {
    scopeKey,
    selectedIds: selected,
    effectiveIds: effective
  }
  if (scopeKey) {
    payload[`${camelizeKey(scopeKey)}Ids`] = selected
    payload[`effective${pascalizeKey(scopeKey)}Ids`] = effective
  }
  return payload
}

export function extractTreeNodes(result) {
  const payload = result?.data !== undefined ? result.data : result
  if (Array.isArray(payload)) return { nodes: payload, meta: {} }
  if (!payload || typeof payload !== 'object') return { nodes: [], meta: {} }
  const nodes = payload.nodes || payload.items || payload.tree || []
  return {
    nodes: Array.isArray(nodes) ? nodes : [],
    meta: payload
  }
}

/** 拆出接口路径与版本命名空间（/api/v1/... → { version:'v1', path:'/...' }） */
export function splitEndpoint(endpoint) {
  const raw = String(endpoint || '').trim()
  if (!raw) return { version: 'v1', path: '' }
  if (raw.startsWith('/api/v2')) return { version: 'v2', path: raw.slice('/api/v2'.length) || '/' }
  if (raw.startsWith('/api/v1')) return { version: 'v1', path: raw.slice('/api/v1'.length) || '/' }
  if (raw.startsWith('/api/')) return { version: 'root', path: raw.slice('/api'.length) || '/' }
  return { version: 'v1', path: raw.startsWith('/') ? raw : `/${raw}` }
}

/** 替换 query/path 中的 {id} 与父数据占位符 */
export function interpolateParams(params, objectId, parentData) {
  const result = {}
  for (const [key, value] of Object.entries(params || {})) {
    if (typeof value === 'string') {
      result[key] = value.replace(/\{([^}]+)\}/g, (match, token) => {
        if (token === 'id') return objectId === undefined || objectId === null ? '' : String(objectId)
        const replaced = parentData?.[token]
        return replaced === undefined || replaced === null ? '' : String(replaced)
      })
    } else {
      result[key] = value
    }
  }
  return result
}
