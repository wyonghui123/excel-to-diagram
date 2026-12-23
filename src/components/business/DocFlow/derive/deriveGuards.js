/**
 * S9-5 U2 单据流工作台入口守卫（纯函数）。
 *
 * 只消费 /doc-flow/rules/effective DTO：
 *   - rule_permissions / append_available / append_blocked_reason / blocked_reason
 *   - derived_capabilities.selection_modes
 * 不读取规则字段自判权限，不复制后端枚举、聚合/分组公式。
 */
const DIRECTION_MODE = {
  push: 'push',
  pull: 'select',
  append: 'append',
}

/** 页面方向 → sources/query 契约 mode（值来自后端 fail-closed 常量） */
export function selectionModeForDirection(direction) {
  return DIRECTION_MODE[direction] || 'select'
}

/**
 * 返回规则的阻断原因（空字符串 = 可用）。
 * 直接使用 DTO 下发的 permission/append/blocked 字段，不做权限推导。
 */
export function resolveBlockedReason(rule, direction = 'push') {
  if (!rule) return ''
  const perms = rule.rule_permissions || {}
  if (direction === 'append') {
    if (rule.append_available === false) {
      return rule.append_blocked_reason || rule.blocked_reason || 'DOC_FLOW_APPEND_UNSUPPORTED'
    }
    if (perms.append === false) {
      return rule.blocked_reason || 'DOC_FLOW_FORBIDDEN'
    }
    return rule.blocked_reason || ''
  }
  if (perms.source_read === false || perms.target_create === false) {
    return 'DOC_FLOW_FORBIDDEN'
  }
  return ''
}

/** 规则能力是否覆盖当前方向（selection_modes 由 DTO 下发，缺失时不臆断） */
export function supportsDirection(rule, direction = 'push') {
  const modes = rule?.derived_capabilities?.selection_modes
  if (!Array.isArray(modes)) return true
  return modes.includes(selectionModeForDirection(direction))
}

/** 错误消息（前端不硬编码业务错误文案，优先用后端返回的 message） */
export function errorMessage(error) {
  if (!error) return ''
  return error.message || error.code || '请求失败'
}

/** 后端可操作修复提示（403/409 等原样展示） */
export function errorFixHint(error) {
  if (!error) return ''
  return error.fixHint
    || error.fix_hint
    || error.details?.fix_hint
    || error.responseData?.fix_hint
    || ''
}
