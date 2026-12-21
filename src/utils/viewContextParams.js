/**
 * [OM-UI-P0 2026-12-19] 视图上下文参数映射（通用纯函数）。
 *
 * YAML 的 params_from_context 形态：{ 后端参数名: 上下文字段名 }，
 * 上下文字段只允许通用层声明的 as_of / include_history（校验器已收紧）。
 * 未注入视图上下文（旧页面）时返回空对象，不改变任何请求参数。
 */
export const VIEW_CONTEXT_PARAM_KEYS = Object.freeze(['as_of', 'include_history'])

export function readViewContextValue(viewContext, key) {
  if (!viewContext || !VIEW_CONTEXT_PARAM_KEYS.includes(key)) return undefined
  if (key === 'as_of') return viewContext.asOf || undefined
  if (key === 'include_history') return viewContext.includeHistory ? '1' : '0'
  return undefined
}

export function buildParamsFromContext(mapping, viewContext) {
  const params = {}
  if (!mapping || typeof mapping !== 'object' || !viewContext) return params
  for (const [targetKey, contextKey] of Object.entries(mapping)) {
    const value = readViewContextValue(viewContext, contextKey)
    if (value === undefined || value === null || value === '') continue
    params[targetKey] = value
  }
  return params
}

/**
 * 通用只读动作判定：历史时点视图下仅允许查看/导出类动作，其余按写动作拦截。
 */
const READONLY_ALLOWED_KEYWORDS = Object.freeze([
  'export', 'detail', 'view', 'refresh', 'print', 'preview', 'query', 'search'
])

export function isActionBlockedInReadonly(action) {
  const key = String(action?.key || action?.action || action?.id || '').toLowerCase()
  if (!key) return true
  return !READONLY_ALLOWED_KEYWORDS.some((kw) => key.includes(kw))
}
