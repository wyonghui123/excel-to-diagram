/**
 * 校验错误归一化（spec-error-warning-framework FR-005 / FR-14）。
 *
 * 后端有两种错误承载形式：
 *   1. 统一 Message DTO `messages[]`（优先）：
 *        { message_code, message_type: E/W/I/S, message_kind, disposition,
 *          error_code, text, params, field_id, source }
 *   2. 旧式 `errors[]` / `details[]`：
 *        { field_id, field_name, rule, message, error_code, i18n_key, params }
 *
 * 前端需要三件事：
 *   1. 按字段定位（field_id 与表单 key 一致）→ 字段级高亮 + 文案（仅 E）；
 *   2. 去重后的消息列表 → 汇总提示（toast / 面板）；
 *   3. 按 E/W/I 分组 → 分级展示（错误阻断 / 警告需确认 / 提示）。
 *
 * `messages[]` 缺失时回退 `errors[]`（再回退 `details[]`），并忽略空项。
 */

const SEVERITIES = ['E', 'W', 'I', 'S']

function _pick(item, ...keys) {
  for (const key of keys) {
    const value = item?.[key]
    if (value !== undefined && value !== null && value !== '') return value
  }
  return ''
}

function _emptyGrouped() {
  return { E: [], W: [], I: [], S: [] }
}

function _collect(items, readText, readType) {
  const fieldErrors = {}
  const messages = []
  const grouped = _emptyGrouped()
  const seen = new Set()

  for (const item of items) {
    if (!item || typeof item !== 'object') continue

    const fieldKey = String(_pick(item, 'field_id', 'fieldId', 'field_name', 'fieldName'))
    const text = String(readText(item))
    if (!text) continue

    const type = String(readType(item) || 'E').toUpperCase()
    const severity = SEVERITIES.includes(type) ? type : 'E'

    const dedupeKey = `${severity}|${fieldKey}|${_pick(item, 'rule')}|${text}`
    if (seen.has(dedupeKey)) continue
    seen.add(dedupeKey)

    // 只有阻断级错误才落到字段高亮；W/I 不至于让用户无法提交
    if (severity === 'E' && fieldKey && !fieldErrors[fieldKey]) {
      fieldErrors[fieldKey] = text
    }
    if (!messages.includes(text)) {
      messages.push(text)
      grouped[severity].push(text)
    }
  }

  return { fieldErrors, messages, grouped }
}

/**
 * @param {object|null} result - boService 返回的 { success, message, messages?, errors?, details? }
 * @returns {{
 *   fieldErrors: Record<string, string>,
 *   messages: string[],
 *   grouped: Record<'E'|'W'|'I'|'S', string[]>
 * }}
 */
export function normalizeValidationErrors(result) {
  if (Array.isArray(result?.messages) && result.messages.length > 0) {
    return _collect(result.messages, (item) => _pick(item, 'text', 'message'),
      (item) => item?.message_type)
  }

  const raw = Array.isArray(result?.errors) && result.errors.length > 0
    ? result.errors
    : (Array.isArray(result?.details) ? result.details : [])

  return _collect(raw, (item) => _pick(item, 'message', 'msg'),
    (item) => item?.message_type)
}

export default normalizeValidationErrors
