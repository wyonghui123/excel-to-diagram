/**
 * 规则中心 API 客户端（FR-014 / FR-015）
 *
 * 全部为只读端点，统一返回 { success, data }。
 */
import { apiRoot, apiV2 } from '@/utils/httpClient'

/** 规则中心视图元数据（页签 / 列 / 详情分区唯一数据源）。 */
export function getRuleCenterViewConfig() {
  return apiV2.get('/rules/view-config')
}

let _viewConfigCache = null

/**
 * 视图元数据的进程内缓存（多页面共用页签/文案映射，避免重复请求）。
 * 规则中心页面仍用 getRuleCenterViewConfig() 以便手动刷新。
 */
export function getRuleCenterViewConfigCached() {
  if (!_viewConfigCache) {
    _viewConfigCache = getRuleCenterViewConfig().catch((err) => {
      _viewConfigCache = null
      throw err
    })
  }
  return _viewConfigCache
}

/** 规则目录（多来源聚合）。 */
export function listRules(params = {}) {
  return apiV2.get('/rules', { params })
}

/** 规则详情。 */
export function getRule(ruleKey) {
  return apiV2.get(`/rules/${encodeURIComponent(ruleKey)}`)
}

/** 单据推导链（IF-007）。 */
export function getRuleTrace(objectType, recordId, params = {}) {
  return apiV2.get(`/bo/${objectType}/${recordId}/rule-trace`, { params })
}

/** 单场景解释（IF-003）。 */
export function explainRule(objectType, payload) {
  return apiV2.post(`/bo/${objectType}/rules/explain`, payload)
}

/** 规则试算（IF-008，只读）：config_mode=baseline|draft|both。 */
export function simulateRule(payload) {
  return apiV2.post('/rules/simulate', payload)
}

/** 保存配置草稿（target=control_parameter_value|line_type_assignment）。 */
export function saveRuleConfigDraft(payload) {
  return apiV2.post('/rules/config/draft', payload)
}

/** 校验并发布草稿。 */
export function publishRuleConfig(payload) {
  return apiV2.post('/rules/config/publish', payload)
}

/** 按上一发布版本回滚。 */
export function rollbackRuleConfig(payload) {
  return apiV2.post('/rules/config/rollback', payload)
}

/** 配置发布 / 回滚历史（audit_logs）。 */
export function getRuleConfigHistory(params = {}) {
  return apiV2.get('/rules/config/history', { params })
}

/** 单条规则创建 / 更新草稿（payload.rule_key 指定规则）。 */
export function createRuleDraft(payload) {
  return apiV2.post('/rules', payload)
}

/** 单条规则更新草稿（键取自路径）。 */
export function updateRuleDraft(ruleKey, payload = {}) {
  return apiV2.put(`/rules/${encodeURIComponent(ruleKey)}`, payload)
}

/** 删除单条规则草稿（无草稿时后端返回 404）。 */
export function discardRuleDraft(ruleKey, params = {}) {
  return apiV2.delete(`/rules/${encodeURIComponent(ruleKey)}`, { params })
}

/** 规则声明健康检查（health 页签，R-A10）。 */
export function listRuleHealth() {
  return apiV2.get('/rules/health')
}

/** 对象事实目录 + 算子能力声明（M6 / FR-007，条件构建器唯一真源）。 */
export function getRuleFactCatalog(params = {}) {
  return apiV2.get('/rules/fact-catalog', { params })
}

/** 算子能力声明（符号 / 别名 / 字段类型矩阵）。 */
export function getRuleOperatorCatalog() {
  return apiV2.get('/rules/operators')
}

/** 决策表列表 / 详情 / 试算 / 求值（M4 / FR-005，只读）。 */
export function listDecisionTables(params = {}) {
  return apiV2.get('/rules/decision-tables', { params })
}

export function getDecisionTable(code, params = {}) {
  return apiV2.get(`/rules/decision-tables/${encodeURIComponent(code)}`, { params })
}

export function simulateDecisionTable(code, payload = {}) {
  return apiV2.post(`/rules/decision-tables/${encodeURIComponent(code)}/simulate`, payload)
}

export function evaluateDecisionTable(code, payload = {}) {
  return apiV2.post(`/rules/decision-tables/${encodeURIComponent(code)}/evaluate`, payload)
}

/** M10c 规则运营：决策表测试场景 / CSV / where-used / diff。 */
export function listRuleOpsScenarios(code) {
  return apiV2.get(`/rules/ops/decision-tables/${encodeURIComponent(code)}/scenarios`)
}

export function saveRuleOpsScenario(code, payload = {}) {
  return apiV2.post(`/rules/ops/decision-tables/${encodeURIComponent(code)}/scenarios`, payload)
}

export function deleteRuleOpsScenario(code, caseId) {
  return apiV2.delete(
    `/rules/ops/decision-tables/${encodeURIComponent(code)}/scenarios/${encodeURIComponent(caseId)}`)
}

export function runRuleOpsScenario(code, payload = {}) {
  return apiV2.post(
    `/rules/ops/decision-tables/${encodeURIComponent(code)}/scenarios/run`, payload)
}

export function exportRuleOpsCsv(code, params = {}) {
  return apiV2.get(`/rules/ops/decision-tables/${encodeURIComponent(code)}/csv/export`, { params })
}

export function importRuleOpsCsv(code, payload = {}) {
  return apiV2.post(`/rules/ops/decision-tables/${encodeURIComponent(code)}/csv/import`, payload)
}

export function getRuleOpsWhereUsed(params = {}) {
  return apiV2.get('/rules/ops/where-used', { params })
}

export function diffRuleOpsDecisionTable(code) {
  return apiV2.get(`/rules/ops/decision-tables/${encodeURIComponent(code)}/diff`)
}

export function diffRuleOpsBundles(payload = {}) {
  return apiV2.post('/rules/ops/bundles/diff', payload)
}

/** M9b-3 自定义字段管理（CRUD / rename / status / references）。 */
export function listRuleCustomFields(params = {}) {
  return apiV2.get('/rules/custom-fields', { params })
}

export function createRuleCustomField(payload = {}) {
  return apiV2.post('/rules/custom-fields', payload)
}

export function getRuleCustomField(objectId, fieldId) {
  return apiV2.get(
    `/rules/custom-fields/${encodeURIComponent(objectId)}/${encodeURIComponent(fieldId)}`)
}

export function updateRuleCustomField(objectId, fieldId, payload = {}) {
  return apiV2.put(
    `/rules/custom-fields/${encodeURIComponent(objectId)}/${encodeURIComponent(fieldId)}`,
    payload)
}

export function renameRuleCustomField(objectId, fieldId, payload = {}) {
  return apiV2.post(
    `/rules/custom-fields/${encodeURIComponent(objectId)}/${encodeURIComponent(fieldId)}/rename`,
    payload)
}

export function setRuleCustomFieldStatus(objectId, fieldId, status) {
  return apiV2.post(
    `/rules/custom-fields/${encodeURIComponent(objectId)}/${encodeURIComponent(fieldId)}/status`,
    { status })
}

export function deleteRuleCustomField(objectId, fieldId) {
  return apiV2.delete(
    `/rules/custom-fields/${encodeURIComponent(objectId)}/${encodeURIComponent(fieldId)}`)
}

export function getRuleCustomFieldReferences(objectId, fieldId) {
  return apiV2.get(
    `/rules/custom-fields/${encodeURIComponent(objectId)}/${encodeURIComponent(fieldId)}/references`)
}

/** 命名决策列表 / 求值（M5 / FR-006，只读）。 */
export function listDecisionDefinitions(params = {}) {
  return apiV2.get('/rules/decision-definitions', { params })
}

export function evaluateDecisionDefinition(key, payload = {}) {
  return apiV2.post(`/rules/decision-definitions/${encodeURIComponent(key)}/evaluate`, payload)
}

/** 活动挂起列表（spec-rule-model §12.4 M7-3）：只返回 released_at IS NULL。 */
export function listRuleHolds(params = {}) {
  return apiRoot.get('/holds', { params })
}

/** 按 id 释放挂起（只置 released_by / released_at，不删行）。 */
export function releaseRuleHold(holdId, payload = {}) {
  return apiRoot.post(`/holds/${encodeURIComponent(holdId)}/release`, payload)
}

/** 包导入零写入计划（CD-4：manifest + tenant_id）。 */
export function planRulePackage(payload = {}) {
  return apiV2.post('/rules/packages/plan', payload)
}

/** 包导入 apply（需审批环境变量；账本幂等记录）。 */
export function applyRulePackage(payload = {}) {
  return apiV2.post('/rules/packages/apply', payload)
}

/** 导出租户配置行为 CP manifest zip（返回 zip_base64 + sha256）。 */
export function exportRulePackage(payload = {}) {
  return apiV2.post('/rules/packages/export', payload)
}

/** 包部署账本列表。 */
export function listRulePackageDeployments(params = {}) {
  return apiV2.get('/rules/packages/deployments', { params })
}

/** 包部署账本单条详情。 */
export function getRulePackageDeployment(deploymentId) {
  return apiV2.get(`/rules/packages/deployments/${encodeURIComponent(deploymentId)}`)
}