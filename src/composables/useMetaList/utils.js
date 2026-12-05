/**
 * useMetaList/utils.js - 纯工具函数（无 setup 依赖, 无副作用）
 *
 * v3.6 Phase 3.1 拆分：从 useMetaList.js 提取
 *   风险: 0 (纯函数, 无 Vue 依赖, 无 setup 上下文)
 *
 * 不包含:
 *   - handleError (留在 useMetaList/index.js, 因为它依赖 i18nT + ElMessage)
 *   - any 响应式状态
 *   - 任何 composable 依赖
 *
 * 公共 API (供外部组件 / 其他子模块引用):
 *   - formatDate (被 AuditLogManagement / SystemAdmin / InlineEditCell 使用)
 *   - truncateText (MetaList 模板)
 *   - getStatusTagType (MetaList 模板)
 */

import { ElMessage } from 'element-plus'
import { dateFormatService } from '@/services/platform/DateFormatService'
import { t as i18nT } from '@/i18n'

// [DBG 2026-09-04] 产线 console 噪音治理: window 探测 useDebugMode 注册的 __archPage.debug,
//   仅 ?mode=debug 时输出. useMetaList 是高频调用 composable, 之前 refresh × 8 + stale × 7/会话
//   刷屏. 产线静默, 排查者调 window.__consoleBuffer.getLogs() 即可取全量.
export const _dbgLog = (...args) => { const d = (typeof window !== 'undefined' && window.__archPage && window.__archPage.debug); if (d && d.isDebug) d.debugLog(...args) }
export const _dbgTrace = (...args) => { const d = (typeof window !== 'undefined' && window.__archPage && window.__archPage.debug); if (d && d.isDebug && typeof d.debugTrace === 'function') d.debugTrace(...args) }

/**
 * 统一的错误处理函数
 * @param {string} context - 操作上下文描述
 * @param {Error} error - 错误对象
 * @param {Object} options - 选项 { showMessage: boolean, defaultMessage: string, t?: Function }
 */
export function handleError(context, error, options = {}) {
  const { showMessage = true, defaultMessage, t = i18nT } = options

  console.error(`[useMetaList] ${context}:`, error)

  // [FIX 2026-06-08] 403 权限不足不弹错误 toast（避免无意义干扰），由页面显示权限提示
  const errorCode = error?.response?.status || error?.status || error?.code
  if (errorCode === 403) {
    return error
  }

  if (showMessage) {
    const message = error?.response?.data?.error ||
                    error?.message ||
                    error?.msg ||
                    (defaultMessage || t('metaList.loadFailed', '{context}失败', { context }))
    ElMessage.error(message)
  }

  return error
}

/**
 * [B3 2026-11-17] 提取列表行内下发的 available_actions。
 * 任一行带对象型字段即视为新后端；否则返回 null → 调用方回退 actions/evaluate。
 * @param {Array} items - 列表行
 * @returns {Object|null} { [String(id)]: available_actions }
 */
export function _extractInlineAvailability(items) {
  if (!Array.isArray(items) || !items.length) return null
  const map = {}
  let hit = false
  for (const row of items) {
    if (!row || typeof row !== 'object') continue
    const verdicts = row.available_actions
    if (!verdicts || typeof verdicts !== 'object' || Array.isArray(verdicts)) continue
    hit = true
    if (row.id !== undefined && row.id !== null) map[String(row.id)] = verdicts
  }
  return hit ? map : null
}


/**
 * 格式化日期时间
 * @param {*} value - 日期值 (Date / string / timestamp)
 * @param {String} format - 格式化模式 (保留参数, 实际由 dateFormatService 决定)
 * @returns {String} 格式化后的字符串, 失败返回 '-'
 */
export function formatDate(value, format = 'YYYY-MM-DD HH:mm:ss') {
  if (!value) return '-'

  const date = new Date(value)
  if (isNaN(date.getTime())) return '-'

  try {
    return dateFormatService.format(date)
  } catch (e) {
    return '-'
  }
}

/**
 * 截断文本（用于 ellipsis 类型列）
 * @param {String} text - 原始文本
 * @param {Number} maxLength - 最大长度
 * @returns {String} 截断后的文本, 空值返回 '-'
 */
export function truncateText(text, maxLength = 20) {
  if (!text) return '-'
  if (text.length <= maxLength) return text
  return text.substring(0, maxLength) + '...'
}

/**
 * 获取状态标签类型（用于 status/badge 类型的列）
 * Element Plus tag type: 'success' | 'info' | 'warning' | 'danger' | 'primary'
 * @param {*} status - 状态值
 * @param {Object} colorMap - 状态→颜色映射 (覆盖默认)
 * @returns {String} Element Plus tag type, 默认 'info'
 */
export function getStatusTagType(status, colorMap = {}) {
  const map = {
    active: 'success',
    inactive: 'info',
    locked: 'danger',
    enabled: 'success',
    disabled: 'info',
    ...colorMap
  }
  return map[status] || 'info'
}
