/**
 * 值格式化唯一实现（FE-L0 / FR-015 T9）。
 *
 * 金额 / 币种 / 税率 / 数量 / 计量单位，以及 ui_view_config 的 format 词表
 * （date / datetime / decimal / #,##0 系列 / json / duration_seconds）
 * 统一走这里，页面不再各自实现 toFixed / toLocaleString。
 */

/** 空值占位（报表/详情口径）。 */
export const EMPTY_TEXT = '—'

const NUMBER_PATTERN_RE = /^#,##0(?:\.(#+|0+))?$/

/** 空值判定：null / undefined / 空串。 */
export function isBlankValue(value) {
  return value === null || value === undefined || value === ''
}

function toNumber(value) {
  if (typeof value === 'number') return Number.isFinite(value) ? value : NaN
  if (typeof value === 'string' && value.trim() !== '') return Number(value)
  return NaN
}

/**
 * 按 Excel 风格数值格式输出（支持 #,##0 / #,##0.00 / #,##0.###）。
 *
 * @param {*} value
 * @param {{ pattern?: string, maxDecimals?: number, minDecimals?: number, empty?: string }} [options]
 */
export function formatNumber(value, options = {}) {
  const { pattern, maxDecimals = 6, minDecimals = 0, empty = EMPTY_TEXT } = options
  if (isBlankValue(value)) return empty
  const num = toNumber(value)
  if (Number.isNaN(num)) return String(value)

  let maxDigits = maxDecimals
  let minDigits = minDecimals
  if (typeof pattern === 'string' && NUMBER_PATTERN_RE.test(pattern)) {
    const fraction = pattern.split('.')[1] || ''
    maxDigits = fraction.length
    minDigits = (fraction.match(/0/g) || []).length
  }
  return num.toLocaleString('zh-CN', {
    minimumFractionDigits: minDigits,
    maximumFractionDigits: maxDigits,
  })
}

/**
 * 金额：千分位 + 固定小数位。
 *
 * @param {*} value
 * @param {{ decimals?: number, currency?: string, empty?: string }} [options]
 */
export function formatMoney(value, options = {}) {
  const { decimals = 2, currency = '', empty = EMPTY_TEXT } = options
  if (isBlankValue(value)) return empty
  const num = toNumber(value)
  if (Number.isNaN(num)) return empty
  const text = num.toLocaleString('zh-CN', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })
  return currency ? `${currency} ${text}` : text
}

/**
 * 固定小数位、无千分位（金额追溯面板等以 toFixed 为准的存量口径）。
 *
 * @param {*} value
 * @param {number} [decimals]
 * @param {string} [empty]
 */
export function formatFixed(value, decimals = 2, empty = '-') {
  if (isBlankValue(value)) return empty
  const num = toNumber(value)
  if (Number.isNaN(num)) return empty
  const digits = Number.isInteger(decimals) ? decimals : 2
  return num.toFixed(digits)
}

/**
 * 数量：千分位，最多保留 4 位小数。
 *
 * @param {*} value
 * @param {{ maxDecimals?: number, empty?: string }} [options]
 */
export function formatQty(value, options = {}) {
  const { maxDecimals = 4, empty = EMPTY_TEXT } = options
  if (isBlankValue(value)) return empty
  const num = toNumber(value)
  if (Number.isNaN(num)) return empty
  return num.toLocaleString('zh-CN', { maximumFractionDigits: maxDecimals })
}

/**
 * 税率 / 比率。默认按小数输出，asPercent 时乘 100 并追加 %。
 *
 * @param {*} value
 * @param {{ decimals?: number, asPercent?: boolean, empty?: string }} [options]
 */
export function formatRate(value, options = {}) {
  const { decimals = 4, asPercent = false, empty = EMPTY_TEXT } = options
  if (isBlankValue(value)) return empty
  const num = toNumber(value)
  if (Number.isNaN(num)) return String(value)
  const shown = asPercent ? num * 100 : num
  const text = shown.toFixed(decimals)
  return asPercent ? `${text}%` : text
}

/**
 * 计量单位：数量 + 单位，如 "1,200 kg"。
 *
 * @param {*} value
 * @param {string} [uom]
 * @param {{ decimals?: number }} [options]
 */
export function formatUom(value, uom = '', options = {}) {
  const text = formatQty(value, options)
  return uom ? `${text} ${uom}` : text
}

/**
 * 日期 → YYYY-MM-DD（空值返回空串）。
 *
 * @param {*} value
 */
export function formatDate(value) {
  if (isBlankValue(value)) return ''
  if (value instanceof Date) {
    if (Number.isNaN(value.getTime())) return ''
    const y = value.getFullYear()
    const m = String(value.getMonth() + 1).padStart(2, '0')
    const d = String(value.getDate()).padStart(2, '0')
    return `${y}-${m}-${d}`
  }
  const text = String(value)
  const match = text.match(/^(\d{4})-(\d{2})-(\d{2})/)
  return match ? `${match[1]}-${match[2]}-${match[3]}` : text.slice(0, 10)
}

/**
 * 日期时间 → YYYY-MM-DD HH:mm[:ss]；无时间部分时退化为日期。
 *
 * @param {*} value
 */
export function formatDateTime(value) {
  if (isBlankValue(value)) return ''
  if (value instanceof Date) {
    const date = formatDate(value)
    if (!date) return ''
    const hh = String(value.getHours()).padStart(2, '0')
    const mm = String(value.getMinutes()).padStart(2, '0')
    const ss = String(value.getSeconds()).padStart(2, '0')
    return `${date} ${hh}:${mm}:${ss}`
  }
  const text = String(value)
  const match = text.match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(:\d{2})?/)
  if (match) return `${match[1]} ${match[2]}${match[3] || ''}`
  return formatDate(value)
}

/** 秒数 → 1h 2m 3s / 45s。 */
export function formatDurationSeconds(value) {
  if (isBlankValue(value)) return EMPTY_TEXT
  const num = toNumber(value)
  if (Number.isNaN(num)) return String(value)
  const total = Math.max(0, Math.round(num))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  return [hours ? `${hours}h` : '', minutes ? `${minutes}m` : '', `${seconds}s`]
    .filter(Boolean)
    .join(' ')
}

/**
 * ui_view_config / report 声明的 format 词表统一分派。
 *
 * @param {*} value
 * @param {string} [format]
 * @param {object} [options]
 */
export function formatBySpec(value, format, options = {}) {
  if (isBlankValue(value)) return EMPTY_TEXT
  switch (format) {
    case 'date':
      return formatDate(value)
    case 'datetime':
      return formatDateTime(value)
    case 'duration_seconds':
      return formatDurationSeconds(value)
    case 'json':
    case 'json_array':
      return typeof value === 'string' ? value : JSON.stringify(value)
    case 'number':
    case 'decimal':
      return formatNumber(value, options)
    default:
      if (typeof format === 'string' && NUMBER_PATTERN_RE.test(format)) {
        return formatNumber(value, { ...options, pattern: format })
      }
      return String(value)
  }
}