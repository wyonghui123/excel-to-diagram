import { apiV2 } from '@/utils/httpClient'

/** 规则清单（可按源 / 目标 BO 过滤） */
export async function listRules(params = {}) {
  const resp = await apiV2.get('/doc-flow/rules', { params })
  return resp.data
}

/** 上游实例 + 已生成 + 未结量（分页） */
export async function listSources(ruleId, params = {}) {
  const resp = await apiV2.get('/doc-flow/sources', {
    params: { rule_id: ruleId, ...params },
  })
  return resp.data
}

/** 按上游行批量生成本次下游数量 */
export async function deriveDocuments(payload) {
  const resp = await apiV2.post('/doc-flow/derive', payload)
  return resp.data
}

/** 边追溯（源侧或目标侧二选一） */
export async function listEdges(params = {}) {
  const resp = await apiV2.get('/doc-flow/edges', { params })
  return resp.data
}

/** 头→行展开后的上下游追溯（id 可传单据头或行，单次返回 upstream/downstream） */
export async function traceDocuments(params = {}) {
  const resp = await apiV2.get('/doc-flow/trace', { params })
  return resp.data
}

// ---------------------------------------------------------------------------
// [L25 S4] 规则管理 API（草稿/校验/试算/发布/停用/回滚/版本/差异/码表）
// ---------------------------------------------------------------------------

/** 规则详情（当前 effective + 来源/版本号） */
export async function getRule(ruleId) {
  const resp = await apiV2.get(`/doc-flow/rules/${encodeURIComponent(ruleId)}`)
  return resp.data
}

/** 创建/保存租户（或平台）规则草稿 */
export async function createRule(rule, options = {}) {
  const payload = {
    rule,
    expected_version: options.expected_version,
    change_summary: options.change_summary || '',
    based_on_version: options.based_on_version,
  }
  const resp = await apiV2.post('/doc-flow/rules', payload)
  return resp.data
}

/** 更新草稿（expected_version 冲突返回 409） */
export async function updateRule(ruleId, rule, options = {}) {
  const payload = {
    rule,
    expected_version: options.expected_version,
    change_summary: options.change_summary || '',
    based_on_version: options.based_on_version,
  }
  const resp = await apiV2.put(
    `/doc-flow/rules/${encodeURIComponent(ruleId)}`, payload)
  return resp.data
}

/** 发布草稿（完整校验 + 同事务写 revision/effective） */
export async function publishRule(ruleId, options = {}) {
  const payload = {
    version_no: options.version_no,
    expected_version: options.expected_version,
    change_summary: options.change_summary || '',
    package_ref: options.package_ref,
  }
  const resp = await apiV2.post(
    `/doc-flow/rules/${encodeURIComponent(ruleId)}/publish`, payload)
  return resp.data
}

/** 停用规则（租户覆盖或平台基线） */
export async function deprecateRule(ruleId, options = {}) {
  const payload = {
    expected_version: options.expected_version,
    change_summary: options.change_summary || '',
  }
  const resp = await apiV2.post(
    `/doc-flow/rules/${encodeURIComponent(ruleId)}/deprecate`, payload)
  return resp.data
}

/** 回滚：复制旧版本快照生成新版本并生效 */
export async function rollbackRule(ruleId, versionNo, options = {}) {
  const payload = {
    version_no: versionNo,
    expected_version: options.expected_version,
    change_summary: options.change_summary || '',
  }
  const resp = await apiV2.post(
    `/doc-flow/rules/${encodeURIComponent(ruleId)}/rollback`, payload)
  return resp.data
}

/** 版本列表 */
export async function listRuleRevisions(ruleId, params = {}) {
  const resp = await apiV2.get(
    `/doc-flow/rules/${encodeURIComponent(ruleId)}/revisions`, { params })
  return resp.data
}

/** 版本详情（含规范化快照） */
export async function getRuleRevision(ruleId, versionNo) {
  const resp = await apiV2.get(
    `/doc-flow/rules/${encodeURIComponent(ruleId)}/revisions/${versionNo}`)
  return resp.data
}

/** 版本差异 */
export async function diffRuleVersions(ruleId, fromVersion, toVersion) {
  const resp = await apiV2.get(
    `/doc-flow/rules/${encodeURIComponent(ruleId)}/diff`,
    { params: { from: fromVersion, to: toVersion } })
  return resp.data
}

/** [L25 S7-06] 平台基线 vs 当前租户覆盖 diff（只读） */
export async function diffRuleBaseline(ruleId) {
  const resp = await apiV2.get(
    `/doc-flow/rules/${encodeURIComponent(ruleId)}/baseline-diff`)
  return resp.data
}

/** [L25 S7-06] 规则快照 XML 只读视图 */
export async function getRuleXml(ruleId, versionNo) {
  const params = versionNo ? { version: versionNo } : {}
  const resp = await apiV2.get(
    `/doc-flow/rules/${encodeURIComponent(ruleId)}/xml`,
    { params, responseType: 'text', transformResponse: [(d) => d] })
  return typeof resp.data === 'string' ? resp.data : resp.data?.data || ''
}

/** [L25 S7-06] 复制规则/版本为新草稿 */
export async function copyRuleDraft(ruleId, options = {}) {
  const resp = await apiV2.post(
    `/doc-flow/rules/${encodeURIComponent(ruleId)}/copy`, {
      new_rule_id: options.new_rule_id,
      source_version_no: options.source_version_no,
      change_summary: options.change_summary || '',
    })
  return resp.data
}

/** [L25 S7-03] 选单/追加选单只读查询（支持过滤、排序、类型筛选） */
export async function querySources(ruleId, payload = {}) {
  const resp = await apiV2.post('/doc-flow/sources/query', {
    rule_id: ruleId, ...payload,
  })
  return resp.data
}

/**
 * S9-5 U2-01 工作台通用契约方法（仅透传参数与后端 DTO，不复制业务枚举/分组公式）：
 * 失败时抛出带 code/status/fixHint/details 的错误，供 UI 原样展示后端 fix_hint。
 */
function unwrapContractResponse(resp) {
  if (resp && resp.success === false) {
    const error = new Error(resp.message || resp.code || 'DOC_FLOW_REQUEST_FAILED')
    error.code = resp.code || resp.businessCode || ''
    error.status = resp.httpStatus || 0
    error.fixHint = resp.fix_hint || resp.data?.fix_hint || resp.details?.fix_hint || ''
    error.details = resp.details || resp.data?.details || null
    error.responseData = resp.data || null
    throw error
  }
  return resp ? resp.data : null
}

/** 有效规则 DTO（租户覆盖优先 + target_fields/rule_permissions/blocked_reason） */
export async function fetchEffectiveRules(params = {}) {
  const resp = await apiV2.get('/doc-flow/rules/effective', { params })
  return unwrapContractResponse(resp)
}

/** [Q-T3] 只读能力位（当前用户在当前对象可用的调整写能力/阻断原因） */
export async function fetchDocFlowCapabilities(params = {}) {
  const resp = await apiV2.get('/doc-flow/capabilities', { params })
  return unwrapContractResponse(resp)
}

/** 选单候选查询 DTO（服务端分页/过滤 + columns/eligible/already_linked） */
export async function fetchSources(ruleId, payload = {}) {
  const resp = await apiV2.post('/doc-flow/sources/query', {
    rule_id: ruleId, ...payload,
  })
  return unwrapContractResponse(resp)
}

/** 试算 DTO（只读零写入，返回 groups/summary） */
export async function runSimulate(payload = {}) {
  const resp = await apiV2.post('/doc-flow/rules/simulate', payload)
  return unwrapContractResponse(resp)
}

/** [S9-1/S9-5 U4] 通用累计指标只读查询（零写入） */
export async function queryMetrics(payload = {}) {
  const resp = await apiV2.post('/doc-flow/metrics/query', payload)
  return unwrapContractResponse(resp)
}

/** [S9-1/S9-5 U4] 逆向调整预检（零写入） */
export async function reversalPreview(payload = {}) {
  const resp = await apiV2.post('/doc-flow/reversal/preview', payload)
  return unwrapContractResponse(resp)
}

/** [S9-1/S9-5 U4] 退货正向可退量预检（零写入） */
export async function returnablePreview(payload = {}) {
  const resp = await apiV2.post('/doc-flow/returnable/preview', payload)
  return unwrapContractResponse(resp)
}

/** [S9-5 U4-02] 调整预检（零写入；复用 S9-1 逆向/退货预检） */
export async function adjustPreview(payload = {}) {
  const resp = await apiV2.post('/doc-flow/adjust/preview', payload)
  return unwrapContractResponse(resp)
}

/** [S9-5 U4-02] 调整命令（normal 派生 / 结构化追加原语同事务） */
export async function adjustApply(payload = {}) {
  const resp = await apiV2.post('/doc-flow/adjust/apply', payload)
  return unwrapContractResponse(resp)
}

/** 规则校验（纯只读，不写库） */
export async function validateRule(rule) {
  const resp = await apiV2.post('/doc-flow/rules/validate', { rule })
  return resp.data
}

/** 规则试算（纯只读，不写业务表/边/取号/审计） */
export async function simulateRule(payload) {
  const resp = await apiV2.post('/doc-flow/rules/simulate', payload)
  return resp.data
}

/** 码表列表（effective=1 取租户生效映射） */
export async function listLookups(params = {}) {
  const resp = await apiV2.get('/doc-flow/lookups', { params })
  return resp.data
}

/** 码表详情 */
export async function getLookup(lookupCode, params = {}) {
  const resp = await apiV2.get(
    `/doc-flow/lookups/${encodeURIComponent(lookupCode)}`, { params })
  return resp.data
}

/** 整表替换码表行（租户/平台作用域由登录租户决定） */
export async function replaceLookup(lookupCode, rows, options = {}) {
  const resp = await apiV2.put(
    `/doc-flow/lookups/${encodeURIComponent(lookupCode)}`,
    { rows, tenant_id: options.tenant_id })
  return resp.data
}

/** 删除租户码表覆盖（回落平台基线） */
export async function deleteLookup(lookupCode, options = {}) {
  const resp = await apiV2.delete(
    `/doc-flow/lookups/${encodeURIComponent(lookupCode)}`,
    { body: { tenant_id: options.tenant_id } })
  return resp.data
}