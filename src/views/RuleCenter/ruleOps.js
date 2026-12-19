/**
 * M10c 规则运营前端纯函数（场景输入解析 / 结果展示 / 错误摘要）。
 */

export function decisionTableCodeOf(row = {}) {
  const key = String(row?.rule_key || '')
  if (key.startsWith('decision_table:')) {
    return key.slice('decision_table:'.length)
  }
  return String(row?.detail?.code || row?.code || row?.factors?.code || '')
}

export function parseOpsJson(text, label = 'JSON') {
  const raw = String(text ?? '').trim()
  if (!raw) return {}
  try {
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      throw new Error('必须为 JSON 对象')
    }
    return parsed
  } catch (err) {
    throw new Error(`${label}: ${err?.message || 'JSON 格式错误'}`, { cause: err })
  }
}

export function formatOpsResult(value) {
  if (value === undefined || value === null) return ''
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

export function summarizeOpsError(err, fallback = '操作失败') {
  const body = err?.response?.data || err?.data || err || {}
  const message = body?.message || err?.message || fallback
  return String(message)
}
