/**
 * 决策表 / 命名决策编辑器纯函数（便于前端单测，无 Vue 依赖）。
 * [spec-rule-model M4/M5 2026-12-18]
 */

export function parseJsonField(text, label) {
  const raw = String(text ?? '').trim()
  if (!raw) return ''
  try {
    return JSON.parse(raw)
  } catch {
    throw new Error(`${label}: JSON 格式错误`)
  }
}

export function normalizeDecisionTableEntries(detail = {}) {
  const rawEntries = detail.entries || []
  const source = rawEntries.length ? rawEntries : [{
    seq: 1,
    condition_json: '{}',
    output_json: '{}',
    enabled: true,
    effective_from: '',
    effective_to: '',
  }]
  return source.map((item, index) => ({
    seq: Number(item.seq || index + 1),
    condition_json: item.condition_json || JSON.stringify(item.condition || {}, null, 2),
    output_json: item.output_json || JSON.stringify(item.output || {}, null, 2),
    enabled: item.is_enabled !== undefined ? Boolean(item.is_enabled) : item.enabled !== false,
    effective_from: item.effective_from || '',
    effective_to: item.effective_to || '',
  }))
}

export function normalizeDecisionDependencies(detail = {}) {
  return (detail.dependencies || []).map((item, index) => ({
    seq: Number(item.seq || index + 1),
    depends_on_key: item.depends_on_key || '',
  }))
}

export function buildDecisionTablePayload(row, form, entries) {
  return {
    rule_key: row.rule_key,
    name: form.name,
    object_id: form.object_id,
    decision_type: form.decision_type,
    hit_policy: form.hit_policy,
    version: form.version,
    effective_from: form.effective_from,
    effective_to: form.effective_to,
    description: form.description,
    entries: (entries || []).map((item, index) => ({
      seq: Number(item.seq) || index + 1,
      condition_json: parseJsonField(
        item.condition_json, `entries[${index}].condition_json`),
      output_json: parseJsonField(
        item.output_json, `entries[${index}].output_json`),
      enabled: Boolean(item.enabled),
      effective_from: item.effective_from || '',
      effective_to: item.effective_to || '',
    })),
  }
}

export function buildDecisionDefinitionPayload(row, form, dependencies) {
  return {
    rule_key: row.rule_key,
    name: form.name,
    source_kind: form.source_kind,
    source_table_code: form.source_table_code,
    source_object_id: form.source_object_id,
    source_rule_type: form.source_rule_type,
    source_rule_key_prefix: form.source_rule_key_prefix,
    owner: form.owner,
    version: form.version,
    effective_from: form.effective_from,
    effective_to: form.effective_to,
    description: form.description,
    dependencies: (dependencies || []).map((item, index) => ({
      seq: Number(item.seq) || index + 1,
      depends_on_key: item.depends_on_key,
    })),
  }
}
