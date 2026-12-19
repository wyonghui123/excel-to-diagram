/**
 * 包交付面板纯函数（CD-4）：JSON 解析 / 组件清单解析 / 导出摘要。
 * 与面板解耦，便于单测；不复制后端 owner 的组件/字段清单。
 */

export function parseJsonObject(text, label = 'JSON') {
  const raw = String(text ?? '').trim()
  if (!raw) {
    throw new Error(`${label} 不能为空`)
  }
  let value
  try {
    value = JSON.parse(raw)
  } catch (err) {
    throw new Error(`${label} 不是合法 JSON: ${err.message}`, { cause: err })
  }
  if (!value || Array.isArray(value) || typeof value !== 'object') {
    throw new Error(`${label} 必须是 JSON 对象`)
  }
  return value
}

export function parseComponentKinds(text) {
  const items = String(text ?? '')
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)
  return items.length ? items : undefined
}

export function summarizeExportResult(data = {}) {
  const components = Array.isArray(data.components) ? data.components : []
  return {
    package_code: data.package_code || '',
    version: data.version || '',
    manifest_sha256: data.manifest_sha256 || '',
    has_zip: Boolean(data.zip_base64),
    components,
  }
}

export function summarizePlanResult(data = {}) {
  const preview = data.config_plan?.preview || {}
  const items = Array.isArray(preview.items) ? preview.items : []
  return {
    plan_hash: data.plan_hash || '',
    dry_run: data.dry_run,
    write_count: data.write_count ?? null,
    action: data.action || '',
    approval_env: data.approval_env || '',
    disposition_counts: data.disposition_counts || {},
    items,
  }
}

export function formatJson(value) {
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}
