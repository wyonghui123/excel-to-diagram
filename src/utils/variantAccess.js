/**
 * variantAccess - 前端角色→视图变体解析（N3c，2026-12-14）
 *
 * 与后端 `meta/core/ui_config/variant_merge.py::resolve_variant_by_role` 同规则：
 *   - roles 为空/缺省 ⇒ 任意角色命中；
 *   - 否则与用户角色有交集才命中；
 *   - 多命中取 priority 最大，同值取声明顺序在前者；
 *   - 无命中返回 null（调用方走原请求链路）。
 *
 * 边界：只决定「默认展示哪套列」，不构成授权边界（字段可读性仍由 field_policies 兜底）。
 */

/** 角色既可能是字符串，也可能是 `{ name }` 形态（authStore.user.roles） */
export function normalizeRoles(userRoles) {
  return (Array.isArray(userRoles) ? userRoles : [])
    .map(item => (typeof item === 'string' ? item : item?.name))
    .filter(Boolean)
    .map(name => String(name).trim().toLowerCase())
    .filter(Boolean)
}

export function resolveVariantByRole(variantAccess, userRoles) {
  if (!variantAccess || typeof variantAccess !== 'object') return null
  const granted = new Set(normalizeRoles(userRoles))
  let best = null
  let bestPriority = null
  for (const [name, cfg] of Object.entries(variantAccess)) {
    if (!cfg || typeof cfg !== 'object') continue
    const roles = normalizeRoles(cfg.roles)
    if (roles.length && !roles.some(role => granted.has(role))) continue
    const priority = Number.isInteger(cfg.priority) ? cfg.priority : 0
    if (bestPriority === null || priority > bestPriority) {
      best = name
      bestPriority = priority
    }
  }
  return best
}

/**
 * 从 ui-meta 响应里取 `meta.variant_access` 并解析默认变体名。
 * 未声明索引 / 取角色失败 ⇒ null（不抛错、不改请求链路）。
 */
export function pickVariantName(uiMeta, getUserRoles) {
  const access = uiMeta?.meta?.variant_access
  if (!access || typeof access !== 'object' || !Object.keys(access).length) return null
  let roles = []
  try {
    roles = getUserRoles?.() || []
  } catch {
    roles = []
  }
  return resolveVariantByRole(access, roles)
}
