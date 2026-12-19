/** M9b-3 自定义字段管理纯函数（API 响应归一 / 表单拼装）。 */

export function splitPreviousIds(value) {
  return String(value || '')
    .split(',')
    .map(item => item.trim())
    .filter(Boolean)
}

export function buildCreatePayload(form = {}) {
  return {
    object_id: String(form.object_id || '').trim(),
    field_id: String(form.field_id || '').trim(),
    label: String(form.label || '').trim(),
    description: form.description || null,
    data_type: String(form.data_type || 'string').trim().toLowerCase(),
    nullable: form.nullable !== false,
    status: form.status || 'draft',
    previous_ids: splitPreviousIds(form.previous_ids),
  }
}

export function normalizeCustomFieldItems(response) {
  const data = response?.data ?? response
  const items = data?.items
  return Array.isArray(items) ? items : []
}

export function summarizeCustomFieldError(err, fallback = '操作失败') {
  const body = err?.response?.data || err?.data || null
  return body?.message || err?.message || fallback
}

export function formatReferences(response) {
  const data = response?.data ?? response
  const items = data?.items || []
  return JSON.stringify({ total: items.length, items }, null, 2)
}
