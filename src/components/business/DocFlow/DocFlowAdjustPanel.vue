<template>
  <div class="doc-flow-adjust" data-test="adjust-panel">
    <div class="doc-flow-adjust__tabs">
      <button
        type="button"
        data-test="adjust-tab-reversal"
        :class="{ 'is-active': mode === 'reversal' }"
        @click="mode = 'reversal'"
      >调整/冲销预检</button>
      <button
        type="button"
        data-test="adjust-tab-returnable"
        :class="{ 'is-active': mode === 'returnable' }"
        @click="mode = 'returnable'"
      >退货可退量预检</button>
    </div>

    <div class="doc-flow-adjust__readonly-note" data-test="preview-readonly-note">
      只读预览：所有预检接口零写入，不修改边/单据/池。
    </div>
    <div v-if="!writeEnabled && writeDisabledReason" class="doc-flow-adjust__disabled" data-test="write-disabled-reason">
      {{ writeDisabledReason }}
    </div>

    <template v-if="mode === 'reversal'">
      <div v-if="edgesLoading" data-test="edges-loading">加载已有单据流边...</div>
      <div v-else-if="edgesError" class="doc-flow-adjust__error" data-test="edges-error">
        <span data-test="edges-error-message">{{ errorMessage(edgesError) }}</span>
        <span v-if="errorFixHint(edgesError)" data-test="fix-hint">{{ errorFixHint(edgesError) }}</span>
      </div>

      <div v-if="!edgesLoading && !edges.length" class="doc-flow-adjust__empty" data-test="edges-empty">
        暂无可调整的单据流边
      </div>

      <div v-if="edges.length" class="doc-flow-adjust__edges" data-test="adjust-edges">
        <div class="doc-flow-adjust__section-title">已有边（选择原边）</div>
        <div v-if="edgesExpanded" class="doc-flow-adjust__hint" data-test="edges-expanded-hint">
          已按单据头展开 {{ edgesLineCount }} 行后查询关联边
        </div>
        <table class="doc-flow-adjust__table">
          <thead>
            <tr>
              <th>选择</th>
              <th>边</th>
              <th>源 → 目标</th>
              <th>数量</th>
              <th>状态</th>
              <th>类型/流向</th>
              <th>规则/池</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="edge in edges"
              :key="edge.id"
              data-test="adjust-edge-row"
              :data-edge-id="edge.id"
              :class="{ 'is-selected': selectedEdgeId === String(edge.id), 'is-legacy': isLegacyEdge(edge) }"
              @click="selectEdge(edge)"
            >
              <td>
                <input
                  type="radio"
                  name="doc-flow-adjust-edge"
                  data-test="adjust-edge-select"
                  :value="edge.id"
                  :checked="selectedEdgeId === String(edge.id)"
                  @change="selectEdge(edge)"
                >
              </td>
              <td data-test="edge-id">#{{ edge.id }}</td>
              <td>
                {{ edge.source_bo }} #{{ edge.source_id }}{{ edge.source_item ? '/' + edge.source_item : '' }}
                →
                {{ edge.target_bo }} #{{ edge.target_id }}{{ edge.target_item ? '/' + edge.target_item : '' }}
              </td>
              <td data-test="edge-qty">
                {{ edge.quantity }}
                <span v-if="edge.quantity_sign" data-test="edge-sign">({{ edge.quantity_sign }})</span>
              </td>
              <td data-test="edge-status">{{ edge.status }}</td>
              <td data-test="edge-kind">
                {{ edge.edge_kind || 'normal' }}
                <span v-if="edge.flow_direction" data-test="edge-flow-direction">{{ edge.flow_direction }}</span>
                <span v-if="isLegacyEdge(edge)" class="doc-flow-adjust__legacy-flag" data-test="legacy-edge-flag">
                  legacy 兼容数据
                </span>
              </td>
              <td>
                {{ edge.rule_id || '-' }} / {{ edge.pool || '-' }}
                <span v-if="edge.biz_ref_type || edge.biz_ref_id" data-test="edge-biz-ref">
                  {{ edge.biz_ref_type }}:{{ edge.biz_ref_id }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="selectedEdgeLegacy" class="doc-flow-adjust__legacy-reason" data-test="legacy-readonly-reason">
        该边为 legacy 兼容数据（历史状态翻转），只读展示，不可编辑或生成调整计划。
      </div>

      <div v-if="selectedEdge || selectedEdgeId" class="doc-flow-adjust__form" data-test="adjust-form">
        <label>
          <span>调整动作</span>
          <select
            v-model="tier"
            data-test="adjust-tier"
            :disabled="selectedEdgeLegacy"
          >
            <option value="cancel">取消/全额冲销（A 档）</option>
            <option value="partial">部分冲减（B 档）</option>
            <option value="red">红字调整（C 档）</option>
          </select>
        </label>
        <label>
          <span>本次数量</span>
          <input
            v-model="quantity"
            type="number"
            min="0"
            data-test="adjust-qty"
            :disabled="selectedEdgeLegacy"
          >
        </label>
        <button
          type="button"
          data-test="adjust-preview-btn"
          :disabled="selectedEdgeLegacy || previewLoading"
          @click="loadReversalPreview"
        >{{ previewLoading ? '预检中...' : '只读预检' }}</button>
        <template v-if="writeEnabled && !selectedEdgeLegacy">
          <label>
            <span>调整规则</span>
            <select v-model="selectedAdjustRuleId" data-test="adjust-rule">
              <option value="">请选择调整规则</option>
              <option
                v-for="rule in eligibleAdjustRules"
                :key="rule.rule_id"
                :value="rule.rule_id"
              >{{ rule.rule_id }}（{{ rule.edge_kind }}）</option>
            </select>
          </label>
          <label>
            <span>强冲</span>
            <input v-model="force" type="checkbox" data-test="adjust-force">
          </label>
          <label v-if="force">
            <span>强冲原因</span>
            <input v-model="reason" type="text" data-test="adjust-reason">
          </label>
          <button
            type="button"
            data-test="adjust-apply-btn"
            :disabled="!canSubmitAdjust || previewLoading || applyLoading"
            @click="applyAdjust"
          >{{ applyLoading ? '提交中...' : '确认调整' }}</button>
          <span
            v-if="adjustRuleBlockedReason"
            class="doc-flow-adjust__disabled"
            data-test="adjust-rule-blocked"
          >{{ adjustRuleBlockedReason }}</span>
        </template>
      </div>

      <div v-if="applyError" class="doc-flow-adjust__error" data-test="apply-error">
        <span data-test="apply-error-message">{{ errorMessage(applyError) }}</span>
        <span v-if="errorFixHint(applyError)" data-test="fix-hint">{{ errorFixHint(applyError) }}</span>
      </div>
      <div v-if="applyResult" class="doc-flow-adjust__preview" data-test="apply-result">
        调整结果：{{ applyResult.adjust?.edge_kind }} / edge #{{ applyResult.adjust?.new_edge_id }}
        / writes={{ applyResult.writes }}
      </div>

      <div v-if="previewError" class="doc-flow-adjust__error" data-test="preview-error">
        <span data-test="preview-error-message">{{ errorMessage(previewError) }}</span>
        <span v-if="errorFixHint(previewError)" data-test="fix-hint">{{ errorFixHint(previewError) }}</span>
      </div>

      <div v-if="reversalResult" class="doc-flow-adjust__preview" data-test="reversal-preview">
        <div class="doc-flow-adjust__section-title">调整预检结果</div>
        <div data-test="preview-status">
          状态：{{ reversalResult.status }}
          <span data-test="preview-flow-direction">{{ reversalResult.flow_direction }}</span>
          <span data-test="preview-edge-kind">{{ reversalResult.edge_kind }}</span>
          <span data-test="preview-writes">writes={{ reversalResult.writes }}</span>
        </div>

        <div data-test="preview-original-edge">
          原边 #{{ reversalResult.original_edge_id }}：数量 {{ reversalResult.original_edge?.quantity }}，
          状态 {{ reversalResult.original_edge?.status }}，签名 {{ reversalResult.original_edge?.quantity_sign }}
        </div>

        <div v-if="reversalResult.planned_edge" data-test="preview-planned-edge">
          计划边：{{ reversalResult.planned_edge.edge_kind }} / {{ reversalResult.planned_edge.flow_direction }}
          / 签名 {{ reversalResult.planned_edge.quantity_sign }} / 数量 {{ reversalResult.planned_edge.quantity }}
          / reverses #{{ reversalResult.planned_edge.reverses_edge_id }}
        </div>

        <div class="doc-flow-adjust__stats">
          <span data-test="preview-reversible">可冲量：{{ reversalResult.reversible_qty ?? '-' }}</span>
          <span data-test="preview-used">已用：{{ reversalResult.used ?? '-' }}</span>
          <span data-test="preview-remaining">剩余：{{ reversalResult.remaining ?? '-' }}</span>
          <span data-test="preview-pool">池消耗：{{ reversalResult.pool_before ?? '-' }} → {{ reversalResult.pool_after ?? '-' }}</span>
        </div>

        <div v-if="reversalResult.downstream_blockers && reversalResult.downstream_blockers.length" data-test="downstream-blockers">
          <div class="doc-flow-adjust__section-title">下游阻断（{{ reversalResult.downstream_blockers.length }}）</div>
          <div
            v-for="blocker in reversalResult.downstream_blockers"
            :key="blocker.edge_id"
            data-test="downstream-blocker"
          >
            edge #{{ blocker.edge_id }}：{{ blocker.source_bo }} #{{ blocker.source_id }}
            → {{ blocker.target_bo }} #{{ blocker.target_id }}，数量 {{ blocker.quantity }}
          </div>
        </div>

        <div v-if="reversalResult.warnings && reversalResult.warnings.length" data-test="preview-warnings">
          <span
            v-for="(warning, idx) in reversalResult.warnings"
            :key="idx"
            data-test="preview-warning"
          >{{ warning }}</span>
        </div>
      </div>

      <div v-if="metricsResult || metricsError" class="doc-flow-adjust__metrics" data-test="metrics-panel">
        <div class="doc-flow-adjust__section-title">累计指标（只读）</div>
        <template v-if="metricsResult">
          <div data-test="metrics-status">状态：{{ metricsResult.status }}</div>
          <div data-test="metrics-used">已消耗：{{ metricsResult.used ?? '-' }}</div>
          <div data-test="metrics-remaining">剩余：{{ metricsResult.remaining ?? '-' }}</div>
          <div data-test="metrics-breakdowns">明细项：{{ (metricsResult.breakdowns || []).length }}</div>
        </template>
        <div v-else class="doc-flow-adjust__error" data-test="metrics-error">
          <span>{{ errorMessage(metricsError) }}</span>
          <span v-if="errorFixHint(metricsError)" data-test="fix-hint">{{ errorFixHint(metricsError) }}</span>
        </div>
      </div>

      <div v-if="traceSummary" class="doc-flow-adjust__trace" data-test="adjust-trace">
        追溯：上游 {{ traceSummary.upstream?.items?.length ?? 0 }} 条 /
        下游 {{ traceSummary.downstream?.items?.length ?? 0 }} 条
      </div>
    </template>

    <template v-else>
      <div class="doc-flow-adjust__form" data-test="returnable-form">
        <label>
          <span>原单 BO</span>
          <input v-model="returnable.bo" type="text" data-test="returnable-bo">
        </label>
        <label>
          <span>原单 ID</span>
          <input v-model="returnable.id" type="text" data-test="returnable-id">
        </label>
        <label>
          <span>原行</span>
          <input v-model="returnable.item" type="text" data-test="returnable-item">
        </label>
        <label>
          <span>池</span>
          <input v-model="returnable.pool" type="text" data-test="returnable-pool">
        </label>
        <label>
          <span>基准量(可选)</span>
          <input v-model="returnable.base_qty" type="number" min="0" data-test="returnable-base-qty">
        </label>
        <label>
          <span>本次退货数量</span>
          <input v-model="returnable.quantity" type="number" min="0" data-test="returnable-qty">
        </label>
        <button
          type="button"
          data-test="returnable-preview-btn"
          :disabled="returnableLoading"
          @click="loadReturnablePreview"
        >{{ returnableLoading ? '预检中...' : '只读预检' }}</button>
      </div>

      <div v-if="returnableError" class="doc-flow-adjust__error" data-test="returnable-error">
        <span data-test="returnable-error-message">{{ errorMessage(returnableError) }}</span>
        <span v-if="errorFixHint(returnableError)" data-test="fix-hint">{{ errorFixHint(returnableError) }}</span>
      </div>

      <div v-if="returnableResult" class="doc-flow-adjust__preview" data-test="returnable-preview">
        <div class="doc-flow-adjust__section-title">退货预检结果</div>
        <div data-test="returnable-status">
          状态：{{ returnableResult.status }}
          <span data-test="returnable-writes">writes={{ returnableResult.writes }}</span>
        </div>
        <div data-test="returnable-base">基准量：{{ returnableResult.base_qty ?? '-' }}</div>
        <div data-test="returnable-available">可退量：{{ returnableResult.returnable_qty ?? '-' }}</div>
        <div data-test="returnable-used">已退：{{ returnableResult.used ?? '-' }}</div>
        <div data-test="returnable-remaining">剩余可退：{{ returnableResult.remaining ?? '-' }}</div>
        <div v-if="returnableResult.warnings && returnableResult.warnings.length" data-test="returnable-warnings">
          <span
            v-for="(warning, idx) in returnableResult.warnings"
            :key="idx"
            data-test="returnable-warning"
          >{{ warning }}</span>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import {
  adjustApply as applyAdjustRequest, fetchEffectiveRules, listEdges,
  queryMetrics, returnablePreview, reversalPreview, traceDocuments
} from '@/services/domain/X1/docFlowService'
import { errorFixHint, errorMessage } from './derive/deriveGuards'

const props = defineProps({
  objectType: { type: String, required: true },
  objectId: { type: [String, Number], required: true },
  originalEdgeId: { type: [String, Number], default: '' },
  writeDisabledReason: {
    type: String,
    default: '当前环境未开启单据流调整写操作（由后端能力/权限控制），仅提供只读预览。'
  },
  // [S9-5 U4-02] 写路径由调用方按后端能力开关显式开启；默认保守只读
  writeEnabled: { type: Boolean, default: false },
  // [Q-T3] 后端 capabilities 允许的调整规则白名单；null 表示未限制（兼容独立组件测试）
  allowedRuleIds: { type: Array, default: null }
})

const mode = ref('reversal')
const edges = ref([])
const edgesLoading = ref(false)
const edgesError = ref(null)
const edgesExpanded = ref(false)
const edgesLineCount = ref(0)
const traceSummary = ref(null)
const adjustRules = ref([])
const adjustRulesLoading = ref(false)
const selectedAdjustRuleId = ref('')
const TIER_EDGE_KIND = { cancel: 'reversal', partial: 'counter', red: 'red_ink' }

const selectedEdgeId = ref(
  props.originalEdgeId === '' || props.originalEdgeId === null
    ? '' : String(props.originalEdgeId)
)
const tier = ref('cancel')
const quantity = ref('')

const preview = ref(null)
const previewLoading = ref(false)
const previewError = ref(null)
const force = ref(false)
const reason = ref('')
const applyLoading = ref(false)
const applyError = ref(null)
const applyResult = ref(null)

const metricsResult = ref(null)
const metricsError = ref(null)

const returnable = reactive({
  bo: props.objectType,
  id: String(props.objectId ?? ''),
  item: '',
  pool: '',
  base_qty: '',
  quantity: 1
})
const returnableResult = ref(null)
const returnableLoading = ref(false)
const returnableError = ref(null)

const reversalResult = computed(() => preview.value)

function isLegacyEdge(edge) {
  if (!edge) return false
  if (typeof edge.legacy === 'boolean') return edge.legacy
  return String(edge.status || '') === 'reversed'
}

const selectedEdge = computed(() => {
  if (!selectedEdgeId.value) return null
  return edges.value.find((edge) => String(edge.id) === selectedEdgeId.value) || null
})

const selectedEdgeLegacy = computed(() => {
  const edge = selectedEdge.value
  if (edge) return isLegacyEdge(edge)
  return false
})

const eligibleAdjustRules = computed(() => {
  const allowed = Array.isArray(props.allowedRuleIds)
    ? new Set(props.allowedRuleIds.map((id) => String(id)))
    : null
  return adjustRules.value.filter((rule) => (
    rule
    && ['red_ink', 'counter'].includes(String(rule.edge_kind || ''))
    && (!allowed || allowed.has(String(rule.rule_id || '')))
  ))
})

const selectedAdjustRule = computed(() => {
  if (!selectedAdjustRuleId.value) return null
  return eligibleAdjustRules.value.find(
    (rule) => String(rule.rule_id) === String(selectedAdjustRuleId.value)) || null
})

const adjustRuleBlockedReason = computed(() => {
  if (!props.writeEnabled || selectedEdgeLegacy.value) return ''
  if (adjustRulesLoading.value) return '加载可用调整规则中...'
  if (!eligibleAdjustRules.value.length) {
    return '未找到可用的红字/部分冲销调整规则，无法提交调整'
  }
  const expectKind = TIER_EDGE_KIND[tier.value]
  if (!expectKind || expectKind === 'reversal') {
    return '取消/全额冲销不走调整写命令，请通过追加/冲销入口处理'
  }
  if (!eligibleAdjustRules.value.some((rule) => rule.edge_kind === expectKind)) {
    return `未找到可用的 ${expectKind} 类型调整规则，无法提交调整`
  }
  if (!selectedAdjustRule.value) {
    return `请选择 ${expectKind} 类型的调整规则`
  }
  if (selectedAdjustRule.value.edge_kind !== expectKind) {
    return `当前档位需要 ${expectKind} 规则，所选规则为 ${selectedAdjustRule.value.edge_kind}`
  }
  return ''
})

const canSubmitAdjust = computed(() => (
  !!selectedEdgeId.value
  && !selectedEdgeLegacy.value
  && !!reversalResult.value
  && !!selectedAdjustRule.value
  && !adjustRuleBlockedReason.value
))

function syncAdjustRuleForTier() {
  const expectKind = TIER_EDGE_KIND[tier.value]
  const current = selectedAdjustRule.value
  if (current && current.edge_kind === expectKind) return
  const matched = eligibleAdjustRules.value.find(
    (rule) => rule.edge_kind === expectKind)
  selectedAdjustRuleId.value = matched ? matched.rule_id : ''
}

async function loadAdjustRules() {
  adjustRulesLoading.value = true
  try {
    const data = await fetchEffectiveRules({})
    const rules = Array.isArray(data?.rules) ? data.rules : []
    adjustRules.value = rules
    syncAdjustRuleForTier()
  } catch (err) {
    adjustRules.value = []
    selectedAdjustRuleId.value = ''
  } finally {
    adjustRulesLoading.value = false
  }
}

function selectEdge(edge) {
  selectedEdgeId.value = String(edge.id)
  quantity.value = edge.quantity ?? ''
  preview.value = null
  previewError.value = null
  applyResult.value = null
  applyError.value = null
  metricsResult.value = null
  metricsError.value = null
  if (!isLegacyEdge(edge)) loadReversalPreview()
}

async function loadEdges() {
  edgesLoading.value = true
  edgesError.value = null
  try {
    // [S9 T4] 头→行展开后的关联边（复用 trace scope 解析，不再两次 listEdges 拼）
    const res = await listEdges({
      source_bo: props.objectType,
      source_id: props.objectId,
      expand: true
    })
    const merged = res?.items || []
    edgesExpanded.value = res?.expanded === true
    edgesLineCount.value = res?.line_scope?.count || 0
    edges.value = merged
    if (!selectedEdgeId.value && merged.length) {
      selectEdge(merged[0])
    } else if (selectedEdgeId.value) {
      const edge = merged.find((item) => String(item.id) === selectedEdgeId.value)
      if (edge && quantity.value === '') quantity.value = edge.quantity ?? ''
      if (edge && !isLegacyEdge(edge) && !preview.value) loadReversalPreview()
    }
  } catch (err) {
    edgesError.value = err
    edges.value = []
    edgesExpanded.value = false
    edgesLineCount.value = 0
  } finally {
    edgesLoading.value = false
  }
}

async function loadTrace() {
  try {
    traceSummary.value = await traceDocuments({
      bo: props.objectType,
      id: props.objectId
    })
  } catch (err) {
    traceSummary.value = null
  }
}

async function loadMetrics(subject, baseQty) {
  metricsResult.value = null
  metricsError.value = null
  if (!subject || !subject.bo || !subject.id) return
  const payload = {
    metric: 'consumed',
    subject: {
      bo: subject.bo,
      id: String(subject.id),
      item: subject.item || '',
      pool: subject.pool || 'default'
    }
  }
  if (baseQty !== undefined && baseQty !== null) payload.subject.base_qty = baseQty
  try {
    metricsResult.value = await queryMetrics(payload)
  } catch (err) {
    metricsError.value = err
  }
}

async function loadReversalPreview() {
  if (!selectedEdgeId.value || selectedEdgeLegacy.value) return
  const qty = Number(quantity.value)
  if (!Number.isFinite(qty) || qty <= 0) {
    previewError.value = new Error('quantity 必须是大于 0 的有限数')
    preview.value = null
    return
  }
  previewLoading.value = true
  previewError.value = null
  try {
    const payload = {
      original_edge_id: selectedEdgeId.value,
      tier: tier.value,
      quantity: qty
    }
    payload.rule_id = selectedAdjustRule.value?.rule_id || selectedEdge.value?.rule_id
    if (payload.rule_id) {
      const kind = selectedAdjustRule.value?.edge_kind || selectedEdge.value?.edge_kind
      if (kind) payload.edge_kind = kind
    }
    if (force.value) {
      payload.force = true
      const trimmed = String(reason.value || '').trim()
      if (trimmed) payload.reason = trimmed
    }
    const data = await reversalPreview(payload)
    preview.value = data || null
    if (data) {
      await loadMetrics(data.subject, data.base_qty)
    }
  } catch (err) {
    previewError.value = err
    preview.value = null
  } finally {
    previewLoading.value = false
  }
}

async function submitAdjust() {
  if (!selectedEdgeId.value || selectedEdgeLegacy.value) return
  const qty = Number(quantity.value)
  if (!Number.isFinite(qty) || qty <= 0) {
    applyError.value = new Error('quantity 必须是大于 0 的有限数')
    return
  }
  const rule = selectedAdjustRule.value
  if (!rule) {
    applyError.value = new Error(adjustRuleBlockedReason.value || '请选择调整规则')
    return
  }
  if (adjustRuleBlockedReason.value) {
    applyError.value = new Error(adjustRuleBlockedReason.value)
    return
  }
  applyLoading.value = true
  applyError.value = null
  applyResult.value = null
  try {
    const payload = {
      rule_id: rule.rule_id,
      action: 'decrease',
      original_edge_id: selectedEdgeId.value,
      quantity: qty,
      tier: tier.value,
      edge_kind: rule.edge_kind
    }
    if (force.value) {
      payload.force = true
      payload.reason = String(reason.value || '').trim()
    }
    applyResult.value = await applyAdjustRequest(payload)
    // [S9 T4] 成功后刷新边与追溯（保持当前对象上下文）
    await Promise.allSettled([loadEdges(), loadTrace()])
    if (reversalResult.value?.subject) {
      await loadMetrics(reversalResult.value.subject, reversalResult.value.base_qty)
    }
  } catch (err) {
    applyError.value = err
  } finally {
    applyLoading.value = false
  }
}

const applyAdjust = submitAdjust

async function loadReturnablePreview() {
  const qty = Number(returnable.quantity)
  if (!returnable.bo || !returnable.id) {
    returnableError.value = new Error('缺少原单 bo/id')
    returnableResult.value = null
    return
  }
  if (!Number.isFinite(qty) || qty <= 0) {
    returnableError.value = new Error('quantity 必须是大于 0 的有限数')
    returnableResult.value = null
    return
  }
  returnableLoading.value = true
  returnableError.value = null
  try {
    const subject = {
      bo: String(returnable.bo).trim(),
      id: String(returnable.id).trim(),
      item: String(returnable.item || '')
    }
    if (returnable.pool) subject.pool = String(returnable.pool)
    const baseRaw = returnable.base_qty
    if (baseRaw !== '' && baseRaw !== null && baseRaw !== undefined) {
      const baseNum = Number(baseRaw)
      if (!Number.isFinite(baseNum) || baseNum < 0) {
        throw new Error('base_qty 必须是数值')
      }
      subject.base_qty = baseNum
    }
    const payload = { subject, quantity: qty }
    if (subject.base_qty !== undefined) payload.base_qty = subject.base_qty
    returnableResult.value = await returnablePreview(payload)
  } catch (err) {
    returnableError.value = err
    returnableResult.value = null
  } finally {
    returnableLoading.value = false
  }
}

watch(
  () => [props.objectType, props.objectId],
  async () => {
    selectedEdgeId.value = props.originalEdgeId === '' || props.originalEdgeId === null
      ? '' : String(props.originalEdgeId)
    quantity.value = ''
    preview.value = null
    previewError.value = null
    metricsResult.value = null
    metricsError.value = null
    traceSummary.value = null
    applyResult.value = null
    applyError.value = null
    edgesExpanded.value = false
    edgesLineCount.value = 0
    selectedAdjustRuleId.value = ''
    returnable.bo = props.objectType
    returnable.id = String(props.objectId ?? '')
    await Promise.allSettled([loadAdjustRules(), loadEdges(), loadTrace()])
  },
  { immediate: true }
)

watch(tier, () => {
  syncAdjustRuleForTier()
  preview.value = null
  previewError.value = null
  applyResult.value = null
  applyError.value = null
})

watch(quantity, () => {
  preview.value = null
  applyResult.value = null
})

watch([force, reason, selectedAdjustRuleId], () => {
  preview.value = null
  applyResult.value = null
  applyError.value = null
})

defineExpose({
  edges, selectedEdgeId, selectedEdgeLegacy, reversalResult, returnableResult,
  applyResult, loadReversalPreview, loadReturnablePreview, applyAdjust,
  selectEdge
})
</script>

<style scoped lang="scss">
.doc-flow-adjust {
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 12px;
}

.doc-flow-adjust__tabs {
  display: flex;
  gap: 8px;

  button {
    border: 1px solid var(--color-border-light, #e5e7eb);
    border-radius: 4px;
    padding: 4px 10px;
    background: var(--color-bg-primary, #fff);
    cursor: pointer;

    &.is-active {
      border-color: var(--color-primary, #409eff);
      color: var(--color-primary, #409eff);
    }
  }
}

.doc-flow-adjust__readonly-note {
  color: var(--color-text-tertiary);
}

.doc-flow-adjust__disabled {
  padding: 4px 8px;
  border-radius: 4px;
  background: var(--color-warning-light, #fdf6ec);
  color: var(--color-warning, #b88230);
}

.doc-flow-adjust__section-title {
  font-weight: 600;
  margin-bottom: 4px;
}

.doc-flow-adjust__table {
  width: 100%;
  border-collapse: collapse;

  th,
  td {
    padding: 4px 6px;
    border-bottom: 1px solid var(--color-border-light, #e5e7eb);
    text-align: left;
    vertical-align: middle;
  }

  tr {
    cursor: pointer;

    &.is-selected {
      background: var(--color-primary-light, #ecf5ff);
    }

    &.is-legacy {
      color: var(--color-text-tertiary);
    }
  }
}

.doc-flow-adjust__legacy-flag {
  margin-left: 4px;
  color: var(--color-warning, #b88230);
}

.doc-flow-adjust__legacy-reason {
  padding: 4px 8px;
  border-radius: 4px;
  background: var(--color-warning-light, #fdf6ec);
  color: var(--color-warning, #b88230);
}

.doc-flow-adjust__form {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 8px;

  label {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  input,
  select {
    width: 120px;
  }
}

.doc-flow-adjust__error {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 4px 8px;
  border-radius: 4px;
  background: var(--color-danger-light, #fef0f0);
  color: var(--color-danger, #d03050);
}

.doc-flow-adjust__preview,
.doc-flow-adjust__metrics,
.doc-flow-adjust__trace {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 6px 8px;
  border: 1px solid var(--color-border-light, #e5e7eb);
  border-radius: 6px;
}

.doc-flow-adjust__stats {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  color: var(--color-text-secondary);
}

.doc-flow-adjust__empty {
  color: var(--color-text-tertiary);
}
</style>
