<!---
  单据流规则工作台（L25 S4-08）
  功能：规则列表 / JSON 草稿编辑 / 校验 / 试算 / 发布 / 停用 / 版本查看与回滚 / 码表维护。
  权限：doc_flow_rule:manage / doc_flow_lookup:manage（无权限隐藏写操作）。
-->
<template>
  <div class="doc-flow-workbench">
    <header class="dfw-header">
      <h2>单据流规则工作台</h2>
      <div class="dfw-actions">
        <button data-test="btn-refresh" @click="reloadAll">刷新</button>
        <button
          v-if="canManageRule"
          data-test="btn-new"
          @click="startNew"
        >新建规则草稿</button>
      </div>
    </header>

    <div v-if="message" class="dfw-message" data-test="message">{{ message }}</div>
    <div v-if="error" class="dfw-error" data-test="error">{{ error }}</div>

    <div v-if="!canRead" class="dfw-empty" data-test="no-permission">
      当前账号没有单据流规则/码表查看权限。
    </div>

    <template v-else>
      <section class="dfw-section">
        <h3>规则列表</h3>
        <table class="dfw-table" data-test="rule-table">
          <thead>
            <tr>
              <th>规则标识</th>
              <th>源 BO</th>
              <th>目标 BO</th>
              <th>池</th>
              <th>状态</th>
              <th>版本</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="rule in rules" :key="rule.rule_id" :data-rule="rule.rule_id">
              <td>{{ rule.rule_id }}</td>
              <td>{{ rule.source_bo }}</td>
              <td>{{ rule.target_bo }}</td>
              <td>{{ rule.pool }}</td>
              <td>{{ rule.status }}</td>
              <td>{{ rule.version_no ?? '-' }}</td>
              <td>
                <button data-test="btn-select" @click="selectRule(rule.rule_id)">
                  查看/编辑
                </button>
                <button
                  v-if="canManageRule"
                  data-test="btn-validate-row"
                  @click="validateByRule(rule)"
                >校验</button>
              </td>
            </tr>
            <tr v-if="!rules.length">
              <td colspan="7" class="dfw-empty">暂无规则</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section v-if="selectedRuleId" class="dfw-section" data-test="editor">
        <h3>规则：{{ selectedRuleId }}</h3>
        <div class="dfw-meta">
          <span>来源：{{ detail?.source || '-' }}</span>
          <span>当前版本：{{ detail?.version_no ?? '-' }}</span>
          <span>状态：{{ detail?.status || '-' }}</span>
          <span v-if="detail?.base?.base_version">基线版本：v{{ detail.base.base_version }}</span>
        </div>
        <div v-if="detail?.base?.stale" class="dfw-error" data-test="base-stale">
          {{ detail.base.reason || '平台基线已更新，租户覆盖需复核' }}
          （平台 v{{ detail.base.platform_version }}）
        </div>
        <div v-if="detail?.status === 'deprecated'" class="dfw-error" data-test="deprecated-tip">
          该规则已停用（deprecated），停用规则不再参与运行期派生。
        </div>
        <label class="dfw-field">
          <span>规则 JSON</span>
          <textarea
            v-model="ruleJson"
            data-test="rule-json"
            rows="12"
            :readonly="!canManageRule"
          />
        </label>
        <div
          v-if="metaFields.length"
          class="dfw-meta"
          data-test="schema-fields"
        >
          <span>规则字段（schema 元数据驱动，含 S9 edge_kind/reversal_anchor/idem_key_fields/origin_ref_fields/return_base_field）：</span>
          <span data-test="flow-direction">流向（只读派生）：{{ flowDirection }}</span>
          <details
            v-for="group in fieldGroups"
            :key="group.key"
            class="dfw-schema-group"
            :data-test="`schema-group-${group.key}`"
            open
          >
            <summary>{{ group.label }}（{{ group.fields.length }}）</summary>
            <div class="dfw-schema-grid">
              <label v-for="field in group.fields" :key="field.field">
                <span :title="field.description || ''">{{ field.label || field.field }}</span>
                <select
                  v-if="schemaWidget(field) === 'select'"
                  :data-test="`schema-field-${field.field}`"
                  :value="schemaValue(field.field)"
                  :disabled="!canManageRule"
                  @change="applySchemaChoice(field, $event.target.value)"
                >
                  <option value="">（默认）</option>
                  <option
                    v-for="opt in fieldOptions(field)"
                    :key="opt"
                    :value="opt"
                  >{{ opt }}</option>
                </select>
                <textarea
                  v-else-if="schemaWidget(field) === 'textarea'"
                  :data-test="`schema-field-${field.field}`"
                  :value="schemaValue(field.field)"
                  :readonly="!canManageRule"
                  rows="2"
                  @input="applySchemaInput(field, $event.target.value)"
                />
                <input
                  v-else
                  :data-test="`schema-field-${field.field}`"
                  :value="schemaValue(field.field)"
                  :disabled="!canManageRule"
                  @change="applySchemaChoice(field, $event.target.value)"
                >
                <span
                  v-if="fieldErrors[field.field]"
                  class="dfw-error"
                  :data-test="`schema-field-error-${field.field}`"
                >{{ fieldErrors[field.field] }}</span>
              </label>
            </div>
          </details>
        </div>
        <div class="dfw-meta" data-test="hook-options">
          <span>注册 hook 选择（仅注册表可选项）：</span>
          <label v-for="stage in hookStages" :key="stage">
            {{ stage }}
            <select
              :data-test="`hook-select-${stage}`"
              :value="currentRuleField(`${stage}_hook`)"
              :disabled="!canManageRule"
              @change="applyHookChoice(stage, $event.target.value)"
            >
              <option value="">不使用</option>
              <option
                v-for="item in (detail?.available_hooks?.[stage] || [])"
                :key="item.hook_id"
                :value="item.hook_id"
              >{{ item.hook_id }}（{{ item.version }}）</option>
            </select>
          </label>
        </div>
        <div class="dfw-actions">
          <button
            v-if="canManageRule"
            data-test="btn-save-draft"
            :disabled="hasSchemaErrors"
            @click="saveDraft"
          >保存草稿</button>
          <button data-test="btn-validate" @click="validateCurrent">校验</button>
          <button data-test="btn-simulate" @click="simulateCurrent">试算</button>
          <button
            v-if="canManageRule"
            data-test="btn-publish"
            :disabled="validationIssues.length > 0 || hasSchemaErrors"
            @click="publishCurrent"
          >发布</button>
          <button
            v-if="canManageRule"
            data-test="btn-deprecate"
            @click="deprecateCurrent"
          >停用</button>
          <button data-test="btn-xml" @click="loadXmlView">XML 只读视图</button>
          <button
            v-if="canManageRule"
            data-test="btn-copy-draft"
            @click="copyCurrentDraft"
          >复制为草稿</button>
          <button
            v-if="revisions.length > 1"
            data-test="btn-diff-prev"
            @click="diffPreviousVersion"
          >对比上一版本</button>
          <button
            data-test="btn-baseline-diff"
            @click="loadBaselineDiff"
          >基线 vs 覆盖 diff</button>
        </div>
        <details v-if="detail?.baseline_rule" data-test="baseline-rule">
          <summary>平台基线快照（只读，租户覆盖不自动覆盖基线）</summary>
          <pre class="dfw-preview">{{ baselineRuleText }}</pre>
        </details>
        <div class="dfw-meta">
          <span>高级字段（JSON 内声明）：selection_conditions / sort_by / aggregation / form_services / base_version / base_hash；check_hook / map_hook / create_hook 仅可填平台已注册 hook ID（校验会返回可用性）</span>
        </div>
        <div class="dfw-meta" data-test="deprecated-fields-hint">
          <span>废弃字段只读提示：merge_key / merge_strategy 已弃用且发布校验会给出 fix_hint，请改用 split_key + aggregation；类型字段按 BO 元数据解析。</span>
        </div>
        <div v-if="canManageRule && selectedRuleId" class="dfw-actions">
          <input v-model="copyTargetRuleId" data-test="copy-target-rule-id" placeholder="新规则标识（留空则复制同规则草稿）" />
        </div>
        <pre v-if="diffText" class="dfw-preview" data-test="diff-view">{{ diffText }}</pre>
        <pre v-if="xmlText" class="dfw-preview" data-test="xml-view">{{ xmlText }}</pre>
        <div v-if="validationIssues.length" class="dfw-issues" data-test="issues">
          <div v-for="(issue, idx) in validationIssues" :key="idx">
            {{ issue.path || issue.field }}: {{ issue.message }}（{{ issue.code }}）
          </div>
        </div>
        <pre v-if="simulationResult" class="dfw-preview" data-test="simulation">{{ simulationText }}</pre>
      </section>

      <section v-if="selectedRuleId" class="dfw-section" data-test="revisions">
        <h3>版本历史</h3>
        <table class="dfw-table">
          <thead>
            <tr>
              <th>版本</th>
              <th>状态</th>
              <th>说明</th>
              <th>发布人</th>
              <th>发布时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="rev in revisions" :key="rev.version_no" :data-version="rev.version_no">
              <td>v{{ rev.version_no }}</td>
              <td>{{ rev.status }}</td>
              <td>{{ rev.change_summary || '-' }}</td>
              <td>{{ rev.published_by || rev.created_by || '-' }}</td>
              <td>{{ rev.published_at || rev.created_at || '-' }}</td>
              <td>
                <button
                  v-if="canManageRule && rev.version_no !== detail?.version_no"
                  data-test="btn-rollback"
                  @click="rollbackTo(rev.version_no)"
                >回滚到此版本</button>
              </td>
            </tr>
            <tr v-if="!revisions.length">
              <td colspan="6" class="dfw-empty">暂无版本记录</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section v-if="canManageLookup" class="dfw-section" data-test="lookups">
        <h3>码表（Lookup）</h3>
        <div class="dfw-actions">
          <input
            v-model="lookupCode"
            data-test="lookup-code"
            placeholder="lookup_code"
          />
          <button data-test="btn-load-lookup" @click="loadLookup">加载</button>
          <button data-test="btn-save-lookup" @click="saveLookup">保存码表</button>
          <button data-test="btn-delete-lookup" @click="removeLookup">删除租户覆盖</button>
        </div>
        <textarea
          v-model="lookupJson"
          data-test="lookup-json"
          rows="8"
          placeholder='[{"source_value":"kg","target_value":"KG","description":""}]'
        />
      </section>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useAuthStore } from '@/stores/authStore'
import {
  copyRuleDraft,
  createRule,
  deleteLookup,
  deprecateRule,
  diffRuleBaseline,
  diffRuleVersions,
  fetchEffectiveRules,
  getRuleXml,
  listLookups,
  listRuleRevisions,
  listRules,
  publishRule,
  replaceLookup,
  rollbackRule,
  simulateRule,
  updateRule,
  validateRule,
  getRule,
} from '@/services/domain/X1/docFlowService'

const authStore = useAuthStore()

const canManageRule = computed(() => authStore.hasPermission('doc_flow_rule:manage'))
const canManageLookup = computed(() => authStore.hasPermission('doc_flow_lookup:manage'))
const canRead = computed(() => {
  return canManageRule.value
    || canManageLookup.value
    || authStore.hasPermission('doc_flow_rule:read')
    || authStore.hasPermission('doc_flow_lookup:read')
    || authStore.hasPermission('*')
})

const rules = ref([])
const selectedRuleId = ref('')
const detail = ref(null)
const ruleJson = ref('')
const revisions = ref([])
const validationIssues = ref([])
const simulationResult = ref(null)
const xmlText = ref('')
const diffText = ref('')
const copyTargetRuleId = ref('')
const message = ref('')
const error = ref('')

const lookupCode = ref('')
const lookupJson = ref('[]')
const hookStages = ['check', 'map', 'create']

// [L25 S9-5-U5-01] schema 驱动字段（来源 effective DTO.configurable_fields/enums）
const metaFields = ref([])
const metaEnums = ref({})
const rawFieldValues = reactive({})
const fieldErrors = reactive({})

const hasSchemaErrors = computed(() => Object.keys(fieldErrors).length > 0)

function schemaWidget(field) {
  if (field?.widget) return String(field.widget)
  if (field?.type === 'json') return 'textarea'
  if (fieldOptions(field).length) return 'select'
  return 'input'
}

function fieldGroupMeta(field) {
  const widget = schemaWidget(field)
  if (widget === 'textarea') {
    return { key: 'json', label: '结构化字段（JSON/多行）' }
  }
  if (widget === 'select') {
    return { key: 'enum', label: '选项字段' }
  }
  return { key: 'basic', label: '基础字段' }
}

const fieldGroups = computed(() => {
  const groups = new Map()
  for (const field of metaFields.value || []) {
    const meta = fieldGroupMeta(field)
    if (!groups.has(meta.key)) {
      groups.set(meta.key, { key: meta.key, label: meta.label, fields: [] })
    }
    groups.get(meta.key).fields.push(field)
  }
  return [...groups.values()]
})

function resetSchemaFieldState() {
  for (const key of Object.keys(rawFieldValues)) delete rawFieldValues[key]
  for (const key of Object.keys(fieldErrors)) delete fieldErrors[key]
}

async function loadSchemaFields() {
  try {
    const data = await fetchEffectiveRules({})
    const rules = Array.isArray(data?.rules) ? data.rules : []
    const first = rules.find((item) => Array.isArray(item?.configurable_fields))
    metaFields.value = first ? first.configurable_fields : []
    metaEnums.value = (first && first.enums) || {}
  } catch (e) {
    metaFields.value = []
    metaEnums.value = {}
  }
}

function fieldOptions(field) {
  if (Array.isArray(field?.enum) && field.enum.length) return field.enum
  const values = metaEnums.value?.[field?.field]
  return Array.isArray(values) ? values : []
}

function schemaValue(fieldName) {
  if (Object.prototype.hasOwnProperty.call(rawFieldValues, fieldName)) {
    return rawFieldValues[fieldName]
  }
  let rule = {}
  try {
    rule = JSON.parse(ruleJson.value || '{}')
  } catch (e) {
    return ''
  }
  const value = rule[fieldName]
  if (value === null || value === undefined) return ''
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function applySchemaInput(field, rawValue) {
  rawFieldValues[field.field] = rawValue
  const rule = parseRuleJson()
  if (!rule) {
    fieldErrors[field.field] = '规则 JSON 非法'
    return
  }
  let value = rawValue
  if (field?.type === 'json') {
    if (String(rawValue).trim() === '') {
      try {
        value = field?.default ? JSON.parse(field.default) : null
      } catch (e) {
        value = null
      }
    } else {
      try {
        value = JSON.parse(rawValue)
      } catch (e) {
        fieldErrors[field.field] = `JSON 解析失败：${e?.message || e}`
        return
      }
    }
  } else if (field?.type === 'integer' || field?.type === 'number') {
    if (rawValue !== '' && !Number.isFinite(Number(rawValue))) {
      fieldErrors[field.field] = '必须是数值'
      return
    }
    value = rawValue === '' ? '' : Number(rawValue)
  }
  delete fieldErrors[field.field]
  rule[field.field] = value
  ruleJson.value = JSON.stringify(rule, null, 2)
}

function applySchemaChoice(field, rawValue) {
  const rule = parseRuleJson()
  if (!rule) return
  let value = rawValue
  if (field?.type === 'json') {
    if (rawValue === '') {
      value = field?.default ? JSON.parse(field.default) : null
    } else {
      try {
        value = JSON.parse(rawValue)
      } catch (e) {
        fieldErrors[field.field] = `JSON 解析失败：${e?.message || e}`
        error.value = `字段 ${field.field} JSON 解析失败: ${e?.message || e}`
        return
      }
    }
    delete fieldErrors[field.field]
    delete rawFieldValues[field.field]
  } else if (field?.type === 'integer' || field?.type === 'number') {
    if (rawValue === '') {
      value = ''
    } else if (Number.isFinite(Number(rawValue))) {
      value = Number(rawValue)
    } else {
      error.value = `字段 ${field.field} 必须是数值`
      return
    }
  }
  rule[field.field] = value
  ruleJson.value = JSON.stringify(rule, null, 2)
}

function currentRuleField(field) {
  try {
    return JSON.parse(ruleJson.value || '{}')[field] || ''
  } catch (e) {
    return ''
  }
}

function applyHookChoice(stage, hookId) {
  const rule = parseRuleJson()
  if (!rule) return
  rule[`${stage}_hook`] = hookId || ''
  ruleJson.value = JSON.stringify(rule, null, 2)
}

const baselineRuleText = computed(() => {
  try {
    return JSON.stringify(detail.value?.baseline_rule || {}, null, 2)
  } catch (e) {
    return String(detail.value?.baseline_rule || '')
  }
})

const simulationText = computed(() => {
  if (!simulationResult.value) return ''
  try {
    return JSON.stringify(simulationResult.value, null, 2)
  } catch (e) {
    return String(simulationResult.value)
  }
})

function resetFeedback() {
  message.value = ''
  error.value = ''
}

function errMessage(e) {
  return e?.message || e?.response?.data?.message || String(e || '操作失败')
}

async function reloadAll() {
  resetFeedback()
  try {
    const data = await listRules({})
    rules.value = (data?.rules || data?.items || []).map((item) => ({ ...item }))
  } catch (e) {
    error.value = errMessage(e)
  }
}

async function selectRule(ruleId) {
  resetFeedback()
  selectedRuleId.value = ruleId
  validationIssues.value = []
  simulationResult.value = null
  xmlText.value = ''
  diffText.value = ''
  copyTargetRuleId.value = ''
  resetSchemaFieldState()
  try {
    const [ruleDetail, revData] = await Promise.all([
      getRule(ruleId),
      listRuleRevisions(ruleId),
    ])
    detail.value = ruleDetail || null
    const current = ruleDetail?.rule || {}
    ruleJson.value = JSON.stringify(current, null, 2)
    revisions.value = revData?.revisions || []
  } catch (e) {
    error.value = errMessage(e)
  }
}

// [S9 T5] flow_direction 只读派生，枚举映射来自后端 effective DTO 元数据
const flowDirection = computed(() => {
  try {
    const parsed = JSON.parse(ruleJson.value || '{}')
    const kind = String(parsed?.edge_kind || 'normal')
    const mapping = metaEnums.value?.flow_direction_by_edge_kind || {}
    return mapping[kind] || ''
  } catch (e) {
    return ''
  }
})

function parseRuleJson() {
  try {
    const parsed = JSON.parse(ruleJson.value || '{}')
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      throw new Error('规则 JSON 必须是对象')
    }
    return parsed
  } catch (e) {
    error.value = '规则 JSON 解析失败: ' + (e?.message || e)
    return null
  }
}

function startNew() {
  resetFeedback()
  selectedRuleId.value = ''
  detail.value = null
  revisions.value = []
  validationIssues.value = []
  resetSchemaFieldState()
  ruleJson.value = JSON.stringify({
    rule_id: '',
    source_bo: '',
    target_bo: '',
    source_qty_field: 'qty',
    target_qty_field: 'qty',
    pool: '',
    condition: '',
    field_map: {},
  }, null, 2)
}

async function saveDraft() {
  resetFeedback()
  const rule = parseRuleJson()
  if (!rule) return
  if (!rule.rule_id) {
    error.value = '缺少 rule_id'
    return
  }
  try {
    let result
    if (detail.value && selectedRuleId.value === rule.rule_id) {
      result = await updateRule(
        rule.rule_id, rule,
        { expected_version: detail.value.version_no })
    } else {
      result = await createRule(rule)
    }
    selectedRuleId.value = rule.rule_id
    message.value = `草稿已保存（v${result?.version_no ?? '-'}）`
    await selectRule(rule.rule_id)
  } catch (e) {
    error.value = errMessage(e)
  }
}

async function validateRulePayload(rule) {
  resetFeedback()
  try {
    const data = await validateRule(rule)
    validationIssues.value = data?.issues || []
    if (!validationIssues.value.length) {
      message.value = '校验通过'
    }
  } catch (e) {
    error.value = errMessage(e)
  }
}

async function validateByRule(rule) {
  await validateRulePayload(rule)
  selectedRuleId.value = rule.rule_id
  ruleJson.value = JSON.stringify(rule, null, 2)
}

async function validateCurrent() {
  const rule = parseRuleJson()
  if (!rule) return
  await validateRulePayload(rule)
}

async function simulateCurrent() {
  resetFeedback()
  const rule = parseRuleJson()
  if (!rule) return
  try {
    simulationResult.value = await simulateRule({
      rule_id: rule.rule_id,
      rule,
      sources: [{ source_id: '1' }],
    })
    message.value = '试算完成（零写入）'
  } catch (e) {
    error.value = errMessage(e)
  }
}

async function publishCurrent() {
  resetFeedback()
  const rule = parseRuleJson()
  if (!rule || !rule.rule_id) {
    error.value = '缺少 rule_id'
    return
  }
  try {
    const result = await publishRule(rule.rule_id, {
      expected_version: detail.value?.version_no,
    })
    message.value = `规则已发布（v${result?.version_no ?? '-'}）`
    await reloadAll()
    await selectRule(rule.rule_id)
  } catch (e) {
    error.value = errMessage(e)
  }
}

async function deprecateCurrent() {
  resetFeedback()
  if (!selectedRuleId.value) return
  try {
    await deprecateRule(selectedRuleId.value, {
      expected_version: detail.value?.version_no,
    })
    message.value = '规则已停用'
    await reloadAll()
    await selectRule(selectedRuleId.value)
  } catch (e) {
    error.value = errMessage(e)
  }
}

async function loadXmlView() {
  resetFeedback()
  if (!selectedRuleId.value) return
  try {
    xmlText.value = await getRuleXml(
      selectedRuleId.value, detail.value?.version_no)
    message.value = 'XML 视图已加载（只读）'
  } catch (e) {
    error.value = errMessage(e)
  }
}

async function copyCurrentDraft() {
  resetFeedback()
  if (!selectedRuleId.value) return
  try {
    const targetId = copyTargetRuleId.value.trim()
    const result = await copyRuleDraft(selectedRuleId.value, {
      new_rule_id: targetId || undefined,
    })
    message.value = `已复制为草稿（v${result?.version_no ?? '-'}）`
    await reloadAll()
    if (targetId) await selectRule(targetId)
  } catch (e) {
    error.value = errMessage(e)
  }
}

async function loadBaselineDiff() {
  resetFeedback()
  if (!selectedRuleId.value) return
  try {
    const data = await diffRuleBaseline(selectedRuleId.value)
    diffText.value = JSON.stringify(data, null, 2)
    message.value = data?.stale
      ? '平台基线已更新，请查看基线 vs 覆盖差异'
      : '基线 vs 覆盖 diff 已加载'
  } catch (e) {
    error.value = errMessage(e)
  }
}

async function diffPreviousVersion() {
  resetFeedback()
  if (!selectedRuleId.value) return
  const versions = revisions.value
    .map((r) => Number(r.version_no))
    .filter((n) => Number.isFinite(n))
    .sort((a, b) => a - b)
  if (versions.length < 2) {
    message.value = '版本不足以对比'
    return
  }
  try {
    const data = await diffRuleVersions(
      selectedRuleId.value, versions[versions.length - 2], versions[versions.length - 1])
    diffText.value = JSON.stringify(data, null, 2)
    message.value = `已对比 v${versions[versions.length - 2]} → v${versions[versions.length - 1]}`
  } catch (e) {
    error.value = errMessage(e)
  }
}

async function rollbackTo(versionNo) {
  resetFeedback()
  if (!selectedRuleId.value) return
  try {
    const result = await rollbackRule(selectedRuleId.value, versionNo, {
      expected_version: detail.value?.version_no,
    })
    message.value = `已回滚生成 v${result?.version_no ?? '-'}`
    await reloadAll()
    await selectRule(selectedRuleId.value)
  } catch (e) {
    error.value = errMessage(e)
  }
}

async function loadLookup() {
  resetFeedback()
  if (!lookupCode.value) {
    error.value = '请输入 lookup_code'
    return
  }
  try {
    const data = await listLookups({ effective: 1 })
    const items = data?.items || []
    const hit = items.find((item) => item.lookup_code === lookupCode.value)
    if (hit && Array.isArray(hit.values)) {
      lookupJson.value = JSON.stringify(hit.values, null, 2)
    } else if (hit && hit.values && typeof hit.values === 'object') {
      lookupJson.value = JSON.stringify(
        Object.entries(hit.values).map(([source_value, target_value]) => ({
          source_value, target_value,
        })), null, 2)
    } else {
      lookupJson.value = '[]'
    }
    message.value = '码表已加载'
  } catch (e) {
    error.value = errMessage(e)
  }
}

function parseLookupRows() {
  try {
    const parsed = JSON.parse(lookupJson.value || '[]')
    if (!Array.isArray(parsed)) {
      throw new Error('码表 JSON 必须是数组')
    }
    return parsed
  } catch (e) {
    error.value = '码表 JSON 解析失败: ' + (e?.message || e)
    return null
  }
}

async function saveLookup() {
  resetFeedback()
  if (!lookupCode.value) {
    error.value = '请输入 lookup_code'
    return
  }
  const rows = parseLookupRows()
  if (!rows) return
  try {
    const result = await replaceLookup(lookupCode.value, rows)
    message.value = `码表已保存（${result?.written ?? rows.length} 行）`
  } catch (e) {
    error.value = errMessage(e)
  }
}

async function removeLookup() {
  resetFeedback()
  if (!lookupCode.value) {
    error.value = '请输入 lookup_code'
    return
  }
  try {
    const result = await deleteLookup(lookupCode.value)
    message.value = `已删除租户覆盖（${result?.deleted ?? 0} 行）`
  } catch (e) {
    error.value = errMessage(e)
  }
}

onMounted(() => {
  if (canRead.value) {
    reloadAll()
    loadSchemaFields()
  }
})
</script>

<style scoped>
.doc-flow-workbench {
  padding: 16px;
  font-size: 13px;
}
.dfw-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}
.dfw-section {
  margin-top: 16px;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  padding: 12px;
}
.dfw-table {
  width: 100%;
  border-collapse: collapse;
}
.dfw-table th,
.dfw-table td {
  border: 1px solid #e5e7eb;
  padding: 6px 8px;
  text-align: left;
}
.dfw-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin: 8px 0;
}
.dfw-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.dfw-field textarea,
.dfw-section textarea,
.dfw-section input {
  width: 100%;
  font-family: monospace;
  box-sizing: border-box;
}
.dfw-message {
  color: #15803d;
  margin: 8px 0;
}
.dfw-error {
  color: #b91c1c;
  margin: 8px 0;
}
.dfw-issues {
  color: #b91c1c;
  margin-top: 8px;
}
.dfw-preview {
  background: #f9fafb;
  padding: 8px;
  overflow: auto;
  max-height: 240px;
}
.dfw-meta {
  display: flex;
  gap: 16px;
  margin-bottom: 8px;
  color: #4b5563;
}
.dfw-empty {
  color: #6b7280;
  text-align: center;
  padding: 12px;
}
</style>
