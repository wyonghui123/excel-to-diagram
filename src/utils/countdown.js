/**
 * countdown - 日期倒计时展示（B2 §5.3 Offer 列表「expires_on 倒计时」）
 *
 * 纯函数：只做日期解析、日期差与文案/等级分级，不取数、不读全局状态；
 * 列表列通过 `renderer: countdown` + `renderer_options` 消费。
 */

const DAY_MS = 24 * 60 * 60 * 1000

/** 取本地零点，避免时分秒导致天数四舍五入抖动 */
export function startOfDay(date) {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate())
}

/**
 * 解析日期值（'YYYY-MM-DD' / ISO 字符串 / Date）
 *
 * @returns {Date|null} 非法值返回 null
 */
export function parseDateOnly(value) {
  if (value instanceof Date) {
    return Number.isNaN(value.getTime()) ? null : startOfDay(value)
  }
  if (value === null || value === undefined || value === '') return null
  const text = String(value).trim()
  const matched = /^(\d{4})-(\d{2})-(\d{2})/.exec(text)
  if (matched) {
    const date = new Date(Number(matched[1]), Number(matched[2]) - 1, Number(matched[3]))
    return Number.isNaN(date.getTime()) ? null : date
  }
  const parsed = new Date(text.replace(' ', 'T'))
  return Number.isNaN(parsed.getTime()) ? null : startOfDay(parsed)
}

/**
 * 目标日期距基准日的天数（负数=已过期）
 *
 * @param {string|Date} target
 * @param {Date} [base] 基准日，默认今天（便于单测注入）
 * @returns {number|null} 无法解析返回 null
 */
export function diffDays(target, base = new Date()) {
  const targetDay = parseDateOnly(target)
  if (!targetDay) return null
  return Math.round((targetDay.getTime() - startOfDay(base).getTime()) / DAY_MS)
}

/**
 * 倒计时文案与等级
 *
 * 等级口径：已过期 / 今天到期 → danger；≤ warning_days → warning；其余 normal。
 *
 * @param {string|Date} value - 截止日期
 * @param {{warning_days?: number}} [options]
 * @param {Date} [base] - 基准日，默认今天
 * @returns {{text: string, level: 'normal'|'warning'|'danger'|'muted'}}
 */
export function formatCountdown(value, options = {}, base = new Date()) {
  const days = diffDays(value, base)
  if (days === null) return { text: '-', level: 'muted' }
  const warningDays = Number.isInteger(options.warning_days) ? options.warning_days : 3
  if (days < 0) return { text: `已过期 ${Math.abs(days)} 天`, level: 'danger' }
  if (days === 0) return { text: '今天到期', level: 'danger' }
  if (days <= warningDays) return { text: `剩 ${days} 天`, level: 'warning' }
  return { text: `剩 ${days} 天`, level: 'normal' }
}
