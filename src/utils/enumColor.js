/**
 * 枚举颜色 → Element Plus el-tag type 的唯一映射（spec T2）。
 *
 * 颜色真源 = schema `fields[].enum_values[].color`（后端经 enum_values / badge_colors 下发）；
 * 前端只做词表归一，不再各自维护 color→type 映射。
 */

const COLOR_TO_TAG_TYPE = {
  success: 'success',
  warning: 'warning',
  danger: 'danger',
  info: 'info',
  primary: 'primary',
  default: 'info',
  error: 'danger',
  green: 'success',
  red: 'danger',
  orange: 'warning',
  blue: 'primary',
  gray: 'info',
  grey: 'info'
}

/**
 * @param {string} color 枚举项 color（大小写不敏感）
 * @returns {string} el-tag type；未识别返回 ''（调用方按场景决定是否回退）
 */
export function resolveEnumTagType(color) {
  if (!color) return ''
  return COLOR_TO_TAG_TYPE[String(color).toLowerCase()] || ''
}