<template>
  <div class="doc-flow-trace" data-test="trace-panel">
    <div v-if="loading" class="doc-flow-trace__loading" data-test="trace-loading">加载追溯数据...</div>
    <div v-if="error" class="doc-flow-trace__error" data-test="trace-error">
      <span data-test="trace-error-message">{{ errorMessage(error) }}</span>
      <span v-if="errorFixHint(error)" data-test="trace-error-fix-hint">{{ errorFixHint(error) }}</span>
    </div>
    <template v-else>
      <p v-if="expanded" class="doc-flow-trace__hint" data-test="trace-expanded">
        已按单据头展开 {{ lineCount }} 行
      </p>
      <div v-if="truncated" class="doc-flow-trace__alert" data-test="trace-truncated">
        行数/边数过多，结果已截断
      </div>

      <h4 class="doc-flow-trace__title">上游来源</h4>
      <div v-if="!loading && !upstream.length" class="doc-flow-trace__empty" data-test="trace-upstream-empty">
        暂无上游来源
      </div>
      <table v-if="upstream.length" class="doc-flow-trace__table" data-test="trace-upstream-table">
        <thead>
          <tr>
            <th>源单据</th>
            <th>源单号</th>
            <th>源行</th>
            <th>数量（净额）</th>
            <th>分项</th>
            <th>类型</th>
            <th>规则</th>
            <th>结构化锚</th>
            <th>边数</th>
            <th>明细</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="item in upstream" :key="bucketKey('u', item)">
            <tr
              data-test="trace-upstream-row"
              :class="{ 'is-legacy': item.legacy, 'is-balanced': item.balanced }"
            >
              <td>{{ item.peer_bo }}</td>
              <td>{{ item.peer_id }}</td>
              <td>{{ item.peer_item || '-' }}</td>
              <td data-test="trace-qty">
                <template v-if="item.quantity_fact === false">
                  <span class="doc-flow-trace__reference-qty" data-test="trace-non-quantity-qty">-</span>
                  <span class="doc-flow-trace__badge is-warning" data-test="trace-non-quantity-badge">非数量关联</span>
                </template>
                <template v-else>
                  {{ formatQty(item.quantity) }}
                  <span v-if="item.balanced" class="doc-flow-trace__badge" data-test="trace-balanced">已平衡</span>
                  <span
                    v-if="item.has_non_quantity"
                    class="doc-flow-trace__badge is-warning"
                    data-test="trace-has-non-quantity"
                  >含非数量边</span>
                </template>
              </td>
              <td data-test="trace-breakdown">{{ breakdownText(item) }}</td>
              <td>
                <span
                  v-for="kind in (item.edge_kinds || [])"
                  :key="kind"
                  class="doc-flow-trace__badge"
                  data-test="trace-edge-kind"
                >{{ edgeKindLabel(kind) }}</span>
              </td>
              <td data-test="trace-rule">
                {{ item.display_rule_id || item.rule_id || '-' }}
                <span
                  v-if="item.legacy"
                  class="doc-flow-trace__badge is-warning"
                  data-test="trace-legacy-badge"
                >legacy 兼容数据（只读）</span>
                <span
                  v-if="item.orphan_compensation"
                  class="doc-flow-trace__badge is-warning"
                  data-test="trace-orphan-badge"
                >链路不完整</span>
                <span
                  v-if="(item.raw_rule_ids || []).length > 1"
                  class="doc-flow-trace__raw-rules"
                  :title="(item.raw_rule_ids || []).join(', ')"
                >{{ item.raw_rule_ids.length }} 个存储规则</span>
              </td>
              <td data-test="trace-biz-refs">{{ bizRefsText(item) }}</td>
              <td data-test="trace-edge-count">
                {{ item.edge_count }}/{{ item.raw_count }}
                <span v-if="item.has_retired" class="doc-flow-trace__badge">含历史边</span>
              </td>
              <td>
                <button
                  v-if="(item.facts || []).length"
                  type="button"
                  class="doc-flow-trace__expand-btn"
                  data-test="trace-facts-toggle"
                  :aria-expanded="expandedKeys.has(bucketKey('u', item))"
                  @click="toggleFacts(bucketKey('u', item))"
                >{{ expandedKeys.has(bucketKey('u', item)) ? '收起' : '展开' }}</button>
              </td>
            </tr>
            <tr
              v-if="expandedKeys.has(bucketKey('u', item))"
              class="doc-flow-trace__facts-row"
              data-test="trace-facts"
            >
              <td colspan="10">
                <div v-for="fact in (item.facts || [])" :key="fact.edge_id" data-test="trace-fact">
                  <span>#{{ fact.edge_id }}</span>
                  <span>{{ edgeKindLabel(fact.edge_kind) }}</span>
                  <span>{{ fact.flow_direction || '-' }}</span>
                  <span
                    data-test="trace-fact-qty"
                    :class="{ 'doc-flow-trace__reference-qty': fact.quantity_fact === false }"
                  >{{ fact.quantity_fact === false
                    ? `参考 ${formatQty(fact.reference_qty ?? fact.quantity)}`
                    : formatQty(fact.signed_qty ?? fact.quantity) }}</span>
                  <span v-if="fact.external" class="doc-flow-trace__badge" data-test="trace-fact-external">外部只读</span>
                  <span v-if="fact.sync_status && fact.sync_status !== 'unknown'">{{ fact.sync_status }}</span>
                  <span v-if="fact.biz_ref_type || fact.biz_ref_id">
                    {{ fact.biz_ref_type }}:{{ fact.biz_ref_id }}
                  </span>
                  <span v-if="fact.reverses_edge_id">冲销 #{{ fact.reverses_edge_id }}</span>
                  <span v-if="fact.legacy" class="doc-flow-trace__badge is-warning">legacy</span>
                  <span v-if="fact.unknown_kind" class="doc-flow-trace__badge is-warning">未知类型</span>
                  <span v-if="fact.status && fact.status !== 'active'">{{ fact.status }}</span>
                </div>
                <div v-if="item.facts_truncated" class="doc-flow-trace__hint" data-test="trace-facts-truncated">
                  明细已截断，仅展示部分边
                  <button
                    v-if="(item.edge_ids || []).length && !item.facts_all_loaded"
                    type="button"
                    class="doc-flow-trace__expand-btn"
                    data-test="trace-load-all-facts"
                    @click="loadAllFacts(item)"
                  >查看全部（最多 200 条）</button>
                  <span v-else-if="item.facts_all_loaded">已加载全部明细</span>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>

      <h4 class="doc-flow-trace__title">下游去向</h4>
      <div v-if="!loading && !downstream.length" class="doc-flow-trace__empty" data-test="trace-downstream-empty">
        暂无下游去向
      </div>
      <table v-if="downstream.length" class="doc-flow-trace__table" data-test="trace-downstream-table">
        <thead>
          <tr>
            <th>目标单据</th>
            <th>目标单号</th>
            <th>目标行</th>
            <th>数量（净额）</th>
            <th>分项</th>
            <th>类型</th>
            <th>规则</th>
            <th>结构化锚</th>
            <th>边数</th>
            <th>明细</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="item in downstream" :key="bucketKey('d', item)">
            <tr
              data-test="trace-downstream-row"
              :class="{ 'is-legacy': item.legacy, 'is-balanced': item.balanced }"
            >
              <td>{{ item.peer_bo }}</td>
              <td>{{ item.peer_id }}</td>
              <td>{{ item.peer_item || '-' }}</td>
              <td data-test="trace-qty">
                <template v-if="item.quantity_fact === false">
                  <span class="doc-flow-trace__reference-qty" data-test="trace-non-quantity-qty">-</span>
                  <span class="doc-flow-trace__badge is-warning" data-test="trace-non-quantity-badge">非数量关联</span>
                </template>
                <template v-else>
                  {{ formatQty(item.quantity) }}
                  <span v-if="item.balanced" class="doc-flow-trace__badge" data-test="trace-balanced">已平衡</span>
                  <span
                    v-if="item.has_non_quantity"
                    class="doc-flow-trace__badge is-warning"
                    data-test="trace-has-non-quantity"
                  >含非数量边</span>
                </template>
              </td>
              <td data-test="trace-breakdown">{{ breakdownText(item) }}</td>
              <td>
                <span
                  v-for="kind in (item.edge_kinds || [])"
                  :key="kind"
                  class="doc-flow-trace__badge"
                  data-test="trace-edge-kind"
                >{{ edgeKindLabel(kind) }}</span>
              </td>
              <td data-test="trace-rule">
                {{ item.display_rule_id || item.rule_id || '-' }}
                <span
                  v-if="item.legacy"
                  class="doc-flow-trace__badge is-warning"
                  data-test="trace-legacy-badge"
                >legacy 兼容数据（只读）</span>
                <span
                  v-if="item.orphan_compensation"
                  class="doc-flow-trace__badge is-warning"
                  data-test="trace-orphan-badge"
                >链路不完整</span>
                <span
                  v-if="(item.raw_rule_ids || []).length > 1"
                  class="doc-flow-trace__raw-rules"
                  :title="(item.raw_rule_ids || []).join(', ')"
                >{{ item.raw_rule_ids.length }} 个存储规则</span>
              </td>
              <td data-test="trace-biz-refs">{{ bizRefsText(item) }}</td>
              <td data-test="trace-edge-count">
                {{ item.edge_count }}/{{ item.raw_count }}
                <span v-if="item.has_retired" class="doc-flow-trace__badge">含历史边</span>
              </td>
              <td>
                <button
                  v-if="(item.facts || []).length"
                  type="button"
                  class="doc-flow-trace__expand-btn"
                  data-test="trace-facts-toggle"
                  :aria-expanded="expandedKeys.has(bucketKey('d', item))"
                  @click="toggleFacts(bucketKey('d', item))"
                >{{ expandedKeys.has(bucketKey('d', item)) ? '收起' : '展开' }}</button>
              </td>
            </tr>
            <tr
              v-if="expandedKeys.has(bucketKey('d', item))"
              class="doc-flow-trace__facts-row"
              data-test="trace-facts"
            >
              <td colspan="10">
                <div v-for="fact in (item.facts || [])" :key="fact.edge_id" data-test="trace-fact">
                  <span>#{{ fact.edge_id }}</span>
                  <span>{{ edgeKindLabel(fact.edge_kind) }}</span>
                  <span>{{ fact.flow_direction || '-' }}</span>
                  <span
                    data-test="trace-fact-qty"
                    :class="{ 'doc-flow-trace__reference-qty': fact.quantity_fact === false }"
                  >{{ fact.quantity_fact === false
                    ? `参考 ${formatQty(fact.reference_qty ?? fact.quantity)}`
                    : formatQty(fact.signed_qty ?? fact.quantity) }}</span>
                  <span v-if="fact.external" class="doc-flow-trace__badge" data-test="trace-fact-external">外部只读</span>
                  <span v-if="fact.sync_status && fact.sync_status !== 'unknown'">{{ fact.sync_status }}</span>
                  <span v-if="fact.biz_ref_type || fact.biz_ref_id">
                    {{ fact.biz_ref_type }}:{{ fact.biz_ref_id }}
                  </span>
                  <span v-if="fact.reverses_edge_id">冲销 #{{ fact.reverses_edge_id }}</span>
                  <span v-if="fact.legacy" class="doc-flow-trace__badge is-warning">legacy</span>
                  <span v-if="fact.unknown_kind" class="doc-flow-trace__badge is-warning">未知类型</span>
                  <span v-if="fact.status && fact.status !== 'active'">{{ fact.status }}</span>
                </div>
                <div v-if="item.facts_truncated" class="doc-flow-trace__hint" data-test="trace-facts-truncated">
                  明细已截断，仅展示部分边
                  <button
                    v-if="(item.edge_ids || []).length && !item.facts_all_loaded"
                    type="button"
                    class="doc-flow-trace__expand-btn"
                    data-test="trace-load-all-facts"
                    @click="loadAllFacts(item)"
                  >查看全部（最多 200 条）</button>
                  <span v-else-if="item.facts_all_loaded">已加载全部明细</span>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>

      <div v-if="externalRelations.length" class="doc-flow-trace__external" data-test="trace-external-section">
        <h4 class="doc-flow-trace__title">外部协作关系（只读）</h4>
        <p class="doc-flow-trace__hint" data-test="trace-external-hint">
          跨系统/租户关联仅作参考，不计入数量净额，不可调整
        </p>
        <div class="doc-flow-trace__external-grid">
          <div
            v-for="item in externalRelations"
            :key="externalKey(item)"
            class="doc-flow-trace__external-node"
            data-test="trace-external-row"
            :data-peer-instance="item.peer_instance_id || ''"
          >
            <div class="doc-flow-trace__external-head">
              <span class="doc-flow-trace__badge" data-test="trace-external-side">
                {{ item.side === 'downstream' ? '下游' : '上游' }}
              </span>
              <span class="doc-flow-trace__instance-badge" data-test="trace-external-instance">
                {{ item.peer_instance_id || '外部实例' }}
              </span>
              <span data-test="trace-external-peer">
                {{ item.peer_bo }} / {{ item.peer_id }}<template v-if="item.peer_item"> / {{ item.peer_item }}</template>
              </span>
            </div>
            <div>
              <span
                v-for="kind in externalKinds(item)"
                :key="kind"
                class="doc-flow-trace__badge"
                data-test="trace-external-kind"
              >{{ edgeKindLabel(kind) }}</span>
              <span
                v-if="isUnknownKind(item.edge_kind) || item.unknown_kind"
                class="doc-flow-trace__badge is-warning"
                data-test="trace-external-unknown"
              >未知类型</span>
              <span
                v-if="isExternalKind(item.edge_kind)"
                class="doc-flow-trace__badge"
                data-test="trace-external-non-quantity"
              >非数量事实</span>
            </div>
            <div class="doc-flow-trace__reference-qty" data-test="trace-external-ref-qty">
              参考数量 {{ formatQty(item.reference_qty) }}
            </div>
            <div class="doc-flow-trace__external-meta">
              <span>{{ item.display_rule_id || item.rule_id || '-' }}</span>
              <span v-if="item.edge_count">{{ item.edge_count }}/{{ item.raw_count }} 条边</span>
              <span data-test="trace-external-readonly">只读</span>
            </div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'
import { listEdges, traceDocuments } from '@/services/domain/X1/docFlowService'
import { errorFixHint, errorMessage } from './derive/deriveGuards'

const props = defineProps({
  objectType: { type: String, required: true },
  recordId: { type: [String, Number], required: true },
})

const loading = ref(false)
const error = ref(null)
const upstream = ref([])
const downstream = ref([])
const externalRelations = ref([])
const expanded = ref(false)
const lineCount = ref(0)
const truncated = ref(false)
const legend = ref({
  edge_kinds: [],
  quantity_signs: [],
  flow_directions: {},
  quantity_edge_kinds: [],
  non_quantity_edge_kinds: [],
  external_flow_direction: 'external',
  unknown_flow_direction: 'unknown',
})
const expandedKeys = ref(new Set())
let requestSeq = 0

function edgeKindLabel(kind) {
  // 枚举值只消费后端 legend/trace 投影，前端不维护第二份枚举映射
  return kind || '-'
}

function isExternalKind(kind) {
  return (legend.value?.non_quantity_edge_kinds || []).includes(kind)
}

function isUnknownKind(kind) {
  const quantityKinds = legend.value?.quantity_edge_kinds || []
  const nonQuantityKinds = legend.value?.non_quantity_edge_kinds || []
  if (!quantityKinds.length && !nonQuantityKinds.length) return false
  return !quantityKinds.includes(kind) && !nonQuantityKinds.includes(kind)
}

function externalKinds(item) {
  const kinds = item?.edge_kinds || []
  return kinds.length ? kinds : (item?.edge_kind ? [item.edge_kind] : [])
}

function externalKey(item) {
  return [
    item?.side || '',
    item?.peer_instance_id || '',
    item?.peer_bo || '',
    item?.peer_id || '',
    item?.peer_item || '',
    item?.edge_kind || '',
    item?.display_rule_id || item?.rule_id || '',
    item?.pool || '',
  ].join('|')
}

function formatQty(value) {
  const num = Number(value)
  return Number.isFinite(num) ? String(Math.round(num * 1e6) / 1e6) : (value ?? '-')
}

function breakdownText(item) {
  const parts = []
  if (Number(item?.gross_qty || 0)) parts.push(`正向 ${formatQty(item.gross_qty)}`)
  if (Number(item?.red_qty || 0)) parts.push(`红字 ${formatQty(item.red_qty)}`)
  if (Number(item?.counter_qty || 0)) parts.push(`冲销 ${formatQty(item.counter_qty)}`)
  if (Number(item?.reversal_qty || 0)) parts.push(`补偿 ${formatQty(item.reversal_qty)}`)
  return parts.length ? parts.join(' / ') : '-'
}

function bizRefsText(item) {
  const refs = item?.biz_refs || []
  if (!refs.length) return '-'
  return refs
    .slice(0, 2)
    .map((ref) => `${ref.biz_ref_type || '-'}:${ref.biz_ref_id || '-'}`)
    .join('；') + (refs.length > 2 ? ` 等 ${refs.length} 项` : '')
}

function bucketKey(prefix, item) {
  return [
    prefix,
    item?.peer_bo || '',
    item?.peer_id || '',
    item?.peer_item || '',
    item?.display_rule_id || item?.rule_id || '',
    item?.pool || '',
  ].join('|')
}

function toggleFacts(key) {
  const next = new Set(expandedKeys.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedKeys.value = next
}

// [S9 补充] facts 截断时按 edge_ids 下钻前 200 条（与 /edges?edge_ids 上限一致）
async function loadAllFacts(item) {
  const ids = (item.edge_ids || []).slice(0, 200)
  if (!ids.length) return
  const prefix = upstream.value.includes(item) ? 'u' : 'd'
  const key = bucketKey(prefix, item)
  expandedKeys.value = new Set(expandedKeys.value).add(key)
  try {
    const data = await listEdges({ edge_ids: ids.join(',') })
    const items = data?.items || []
    item.facts = items.map((edge) => ({
      edge_id: edge.id,
      edge_kind: edge.edge_kind || 'normal',
      quantity_sign: edge.quantity_sign || 'normal',
      quantity: edge.quantity,
      signed_qty: edge.signed_qty,
      reference_qty: edge.reference_qty,
      quantity_fact: edge.quantity_fact !== false,
      quantity_role: edge.quantity_role || 'fact',
      external: edge.external === true,
      sync_status: edge.sync_status || 'unknown',
      flow_direction: edge.flow_direction,
      reverses_edge_id: edge.reverses_edge_id || '',
      biz_ref_type: edge.biz_ref_type || '',
      biz_ref_id: edge.biz_ref_id || '',
      derived_at: edge.derived_at,
      legacy: edge.legacy === true,
      status: edge.status || 'active',
      unknown_kind: edge.unknown_kind === true,
    }))
    item.facts_all_loaded = true
    item.facts_truncated = (item.edge_ids || []).length > 200
  } catch (err) {
    error.value = err
  }
}

function reset() {
  upstream.value = []
  downstream.value = []
  externalRelations.value = []
  expanded.value = false
  lineCount.value = 0
  truncated.value = false
  expandedKeys.value = new Set()
}

async function reload() {
  const seq = ++requestSeq
  if (!props.recordId && props.recordId !== 0) {
    reset()
    error.value = null
    return
  }
  loading.value = true
  error.value = null
  reset()
  try {
    const data = await traceDocuments({
      bo: props.objectType,
      id: props.recordId,
    })
    if (seq !== requestSeq) return
    upstream.value = data?.upstream?.items || []
    downstream.value = data?.downstream?.items || []
    const external = data?.external_relations || {}
    const externalUp = external.upstream || data?.upstream?.external_items || []
    const externalDown = external.downstream || data?.downstream?.external_items || []
    externalRelations.value = [
      ...externalUp.map((item) => ({ ...item, side: 'upstream' })),
      ...externalDown.map((item) => ({ ...item, side: 'downstream' })),
    ]
    expanded.value = data?.expanded === true
    lineCount.value = data?.line_scope?.count || 0
    truncated.value = data?.truncated === true
    legend.value = data?.legend || legend.value
  } catch (err) {
    if (seq !== requestSeq) return
    error.value = err
    reset()
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

watch(
  () => [props.objectType, props.recordId],
  reload,
  { immediate: true }
)
</script>

<style scoped>
.doc-flow-trace {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
}
.doc-flow-trace__title {
  margin: 12px 0 8px;
  font-size: 14px;
  color: var(--el-text-color-primary, #303133);
}
.doc-flow-trace__hint {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary, #909399);
}
.doc-flow-trace__alert,
.doc-flow-trace__error {
  margin-top: 8px;
  padding: 4px 8px;
  border-radius: 4px;
  background: var(--color-danger-light, #fef0f0);
  color: var(--color-danger, #d03050);
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.doc-flow-trace__alert {
  background: var(--color-warning-light, #fdf6ec);
  color: var(--color-warning, #b88230);
}
.doc-flow-trace__loading,
.doc-flow-trace__empty {
  color: var(--color-text-tertiary, #909399);
}
.doc-flow-trace__table {
  width: 100%;
  border-collapse: collapse;
}
.doc-flow-trace__table th,
.doc-flow-trace__table td {
  padding: 4px 6px;
  border-bottom: 1px solid var(--color-border-light, #e5e7eb);
  text-align: left;
  vertical-align: middle;
}
.doc-flow-trace__table tr.is-legacy {
  color: var(--color-text-tertiary, #909399);
}
.doc-flow-trace__table tr.is-balanced {
  background: var(--color-bg-secondary, #f4f6f8);
}
.doc-flow-trace__badge {
  display: inline-block;
  margin: 0 4px 0 0;
  padding: 0 4px;
  border-radius: 3px;
  background: var(--color-bg-secondary, #f4f6f8);
  color: var(--color-text-secondary, #606266);
}
.doc-flow-trace__badge.is-warning {
  background: var(--color-warning-light, #fdf6ec);
  color: var(--color-warning, #b88230);
}
.doc-flow-trace__raw-rules {
  margin-left: 4px;
  color: var(--color-text-tertiary, #909399);
}
.doc-flow-trace__expand-btn {
  border: 1px solid var(--color-border-light, #e5e7eb);
  border-radius: 3px;
  background: var(--color-bg-primary, #fff);
  cursor: pointer;
  padding: 1px 6px;
}
.doc-flow-trace__facts-row td {
  background: var(--color-bg-secondary, #f4f6f8);
}
.doc-flow-trace__facts-row div {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 2px 0;
}
.doc-flow-trace__reference-qty {
  color: var(--color-text-tertiary, #909399);
}
.doc-flow-trace__external {
  margin-top: 12px;
}
.doc-flow-trace__external-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.doc-flow-trace__external-node {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 220px;
  padding: 6px 8px;
  border: 1px dashed var(--color-border, #c0c4cc);
  border-radius: 4px;
  background: var(--color-bg-secondary, #f4f6f8);
}
.doc-flow-trace__external-head,
.doc-flow-trace__external-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}
.doc-flow-trace__external-meta {
  color: var(--color-text-tertiary, #909399);
}
.doc-flow-trace__instance-badge {
  display: inline-block;
  padding: 0 4px;
  border-radius: 3px;
  background: var(--color-bg-primary, #fff);
  color: var(--color-text-secondary, #606266);
  border: 1px solid var(--color-border-light, #e5e7eb);
}
</style>
