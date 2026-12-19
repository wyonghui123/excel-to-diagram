/**
 * [OM-UI-P0 2026-12-19] 平台业务日期唯一口径（Asia/Shanghai）。
 *
 * 视图上下文（as_of 默认“今天”/只读判定）禁止组件各自 new Date()；
 * 统一经本工具读取业务时区当日日期。服务端始终是生效日期/只读的最终权威。
 */
export const BUSINESS_TIME_ZONE = 'Asia/Shanghai'

export function getBusinessToday(now = new Date()) {
  try {
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: BUSINESS_TIME_ZONE,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit'
    }).format(now)
  } catch (e) {
    return now.toISOString().slice(0, 10)
  }
}

export function isValidDateString(value) {
  if (typeof value !== 'string') return false
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value.trim())
  if (!match) return false
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])]
  if (month < 1 || month > 12 || day < 1 || day > 31) return false
  const date = new Date(Date.UTC(year, month - 1, day))
  return date.getUTCFullYear() === year
    && date.getUTCMonth() === month - 1
    && date.getUTCDate() === day
}
