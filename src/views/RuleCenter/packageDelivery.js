/**
 * 包交付面板纯函数（CD-4 / CD-4u）：JSON 解析 / 组件清单解析 / 导出摘要 /
 * 升级预览筛选与报告导出 / 账本详情摘要。
 * 与面板解耦，便于单测；不复制后端 owner 的组件/字段/处置枚举清单——
 * 筛选项与分组统计一律从 plan 响应动态派生。
 */

export function extractResponseError(response, fallback = '') {
  if (response && response.success === false) {
    return response.message || fallback
  }
  return ''
}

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

export function previewKeyText(key) {
  if (Array.isArray(key)) {
    return key.map((part) => String(part ?? '')).join(' / ')
  }
  return String(key ?? '')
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
    package_code: data.package_code || '',
    package_type: data.package_type || '',
    version: data.version || '',
    previous_version: data.previous_version || '',
    package_sha256: data.package_sha256 || '',
    requires_stage: Boolean(data.requires_stage),
    delivery: data.delivery || '',
    seed_refs: Array.isArray(data.seed_refs) ? data.seed_refs : [],
    seed_track: data.seed_track || '',
    disposition_counts: data.disposition_counts || {},
    report_hash: preview.report_hash || '',
    items,
  }
}

function uniqueSorted(values) {
  return Array.from(new Set(values.filter((value) => value !== ''))).sort()
}

/** 筛选项全部从 plan 响应动态派生（不在前端复制 owner 枚举）。 */
export function previewFilterOptions(items = []) {
  const list = Array.isArray(items) ? items : []
  return {
    entities: uniqueSorted(list.map((item) => String(item?.entity || ''))),
    dispositions: uniqueSorted(
      list.map((item) => String(item?.predicted_disposition || '')),
    ),
    reviewStatuses: uniqueSorted(
      list.map((item) => String(item?.review_status || '')),
    ),
  }
}

/** 按 entity 分组统计，并透传处置计数（不推断/不重算语义）。 */
export function groupPreviewItems(items = []) {
  const list = Array.isArray(items) ? items : []
  const groups = new Map()
  for (const item of list) {
    const entity = String(item?.entity || '-')
    if (!groups.has(entity)) {
      groups.set(entity, { entity, total: 0, by_disposition: {} })
    }
    const group = groups.get(entity)
    const disposition = String(item?.predicted_disposition || '-')
    group.total += 1
    group.by_disposition[disposition] = (group.by_disposition[disposition] || 0) + 1
  }
  return Array.from(groups.values()).sort((a, b) =>
    a.entity.localeCompare(b.entity),
  )
}

export function filterPreviewItems(items = [], filters = {}) {
  const list = Array.isArray(items) ? items : []
  const entity = String(filters.entity || '')
  const disposition = String(filters.disposition || '')
  const reviewStatus = String(filters.reviewStatus || '')
  const keyword = String(filters.keyword || '').trim().toLowerCase()
  return list.filter((item) => {
    if (entity && String(item?.entity || '') !== entity) return false
    if (disposition &&
        String(item?.predicted_disposition || '') !== disposition) return false
    if (reviewStatus &&
        String(item?.review_status || '') !== reviewStatus) return false
    if (keyword) {
      const haystack = [
        item?.component,
        item?.entity,
        previewKeyText(item?.key),
        ...(Array.isArray(item?.changed_fields) ? item.changed_fields : []),
        item?.conflict_priority,
        item?.note,
      ]
        .map((value) => String(value ?? '').toLowerCase())
        .join(' ')
      if (!haystack.includes(keyword)) return false
    }
    return true
  })
}

/**
 * 导出升级预览报告：直接透传 plan 响应中的报告字段（不透传 manifest 等内部字段），
 * 不重算 report_hash / plan_hash。
 */
export function buildPreviewReport(data = {}) {
  const preview = data.config_plan?.preview || {}
  const items = Array.isArray(preview.items) ? preview.items : []
  return {
    package_code: data.package_code || '',
    version: data.version || '',
    previous_version: data.previous_version || '',
    plan_hash: data.plan_hash || '',
    action: data.action || '',
    approval_env: data.approval_env || '',
    dry_run: data.dry_run,
    applied: data.applied,
    write_count: data.write_count ?? null,
    disposition_counts: data.disposition_counts || {},
    report_hash: preview.report_hash || '',
    summary: preview.summary || null,
    items,
  }
}

export function previewReportFileName(report = {}) {
  const code = report.package_code || 'package'
  const version = report.version || '0'
  return `${code}-${version}-plan.json`
}

export function summarizeDeploymentDetail(data = {}) {
  const components = Array.isArray(data.components) ? data.components : []
  return {
    id: data.id ?? '',
    package_code: data.package_code || '',
    package_type: data.package_type || '',
    version: data.version || '',
    previous_version: data.previous_version || '',
    env: data.env || '',
    tenant_id: data.tenant_id ?? '',
    status: data.status || '',
    plan_hash: data.plan_hash || '',
    code_release_id: data.code_release_id || '',
    approval: data.approval || '',
    operator: data.operator || '',
    updated_at: data.updated_at || '',
    components: components.map((item) => ({
      component: item?.component || '',
      result: item?.result || '',
      rows: item?.rows ?? 0,
      code: item?.code || '',
      message: item?.message || '',
    })),
  }
}

export function formatJson(value) {
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}
