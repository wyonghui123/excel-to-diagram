/**
 * 签署域 ui-meta 列的纯展示换算（无业务常量）。
 *
 * 标签/颜色全部来自后端 ui-meta：
 *  - list.columns[].enum_values / badge_colors
 *  - detail.sections[].field_options
 * 本文件只做「取值 → 渲染形态」的机械换算，不维护任何枚举字典。
 */
const TAG_TYPES = new Set(['primary', 'success', 'info', 'warning', 'danger'])

function normalize(value) {
  return value === null || value === undefined ? '' : String(value).toLowerCase()
}

export function findOption(options, value) {
  if (!Array.isArray(options) || !options.length) return null
  const key = normalize(value)
  return options.find((opt) => normalize(opt && opt.value) === key) || null
}

export function optionLabel(options, value) {
  const matched = findOption(options, value)
  if (matched && matched.label) return matched.label
  return value === null || value === undefined || value === '' ? '-' : String(value)
}

export function optionBadgeType(options, value, badgeColors) {
  const matched = findOption(options, value)
  const color = (matched && matched.color)
    || (badgeColors && badgeColors[normalize(value)])
  return TAG_TYPES.has(color) ? color : 'info'
}

export function hasOptions(column) {
  return Array.isArray(column && column.enum_values) && column.enum_values.length > 0
}

export function formatCell(column, value) {
  if (value === null || value === undefined || value === '') return '-'
  if (column && column.type === 'boolean') {
    return value ? '是' : '否'
  }
  const text = String(value)
  const type = column && column.type
  if (type === 'datetime' || /^\d{4}-\d{2}-\d{2}T/.test(text)) {
    return text.replace('T', ' ').replace(/\.\d+Z?$/, '').slice(0, 19)
  }
  return text
}