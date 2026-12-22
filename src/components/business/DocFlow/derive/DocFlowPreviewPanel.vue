<template>
  <div class="doc-flow-preview-panel" data-test="preview-panel">
    <div v-if="loading || previewing" class="doc-flow-preview-panel__loading" data-test="preview-loading">试算中...</div>

    <div v-if="blockingIssues.length" class="doc-flow-preview-panel__issues" data-test="preview-issues">
      <div
        v-for="(issue, idx) in blockingIssues"
        :key="idx"
        data-test="preview-issue"
      >{{ issue.message || issue.code || issue.path }}</div>
    </div>

    <div v-if="noIncludedGroup" class="doc-flow-preview-panel__blocked" data-test="preview-no-group">
      无可生成分组
    </div>

    <div class="doc-flow-preview-panel__actions">
      <button
        type="button"
        data-test="preview-refresh-btn"
        :disabled="!payload || loading || previewing || submitting"
        @click="refreshPreview"
      >{{ previewing ? '预览中...' : '重新预览' }}</button>
      <button
        type="button"
        data-test="preview-submit-btn"
        :disabled="submitDisabled"
        @click="submit"
      >{{ submitLabel }}</button>
      <span
        v-if="disabledReason && !needRepreview"
        class="doc-flow-preview-panel__reason"
        data-test="submit-blocked-reason"
      >{{ disabledReason }}</span>
      <span
        v-if="needRepreview"
        class="doc-flow-preview-panel__reason"
        data-test="repreview-reason"
      >数据可能已变化，请重新预览后再提交</span>
    </div>

    <div v-if="error" class="doc-flow-preview-panel__error" data-test="derive-error">
      <span data-test="derive-error-message">{{ errorMessage(error) }}</span>
      <span v-if="errorFixHint(error)" data-test="fix-hint">{{ errorFixHint(error) }}</span>
      <span
        v-if="failureLocation && (failureLocation.group_key || failureLocation.field || failureLocation.row !== null)"
        class="doc-flow-preview-panel__location"
        data-test="failure-location"
      >定位：group_key={{ failureLocation.group_key || '-' }} / row={{ failureLocation.row ?? '-' }} / field={{ failureLocation.field || '-' }}</span>
    </div>

    <div v-if="result" class="doc-flow-preview-panel__result" data-test="derive-result">
      <div class="doc-flow-preview-panel__result-totals" data-test="result-totals">
        请求 {{ totals.requested ?? 0 }} / 写入 {{ totals.written ?? 0 }} / 重放 {{ totals.replayed ?? 0 }}
      </div>
      <div
        v-if="result.target && result.target.ids && result.target.ids.length"
        class="doc-flow-preview-panel__result-target"
        data-test="result-target"
      >{{ result.target.bo || rule.target_bo }} #{{ result.target.ids.join(', ') }}</div>

      <section
        v-for="(group, idx) in resultGroups"
        :key="group.key || `group-${idx}`"
        class="doc-flow-preview-panel__result-group"
        data-test="result-group"
        :data-group-key="group.group_key"
      >
        <header v-if="group.group_key">
          <span data-test="result-group-key">{{ group.group_key }}</span>
        </header>
        <div class="doc-flow-preview-panel__result-lines">
          <div
            v-for="(entry, lineIdx) in group.entries"
            :key="lineIdx"
            class="doc-flow-preview-panel__result-line"
            data-test="result-line"
          >
            <span data-test="result-line-target">单号 #{{ entry.target_id }}</span>
            <span v-if="entry.target_item !== undefined && entry.target_item !== ''">{{ entry.target_item }}</span>
            <span data-test="result-line-qty">数量 {{ entry.quantity }}</span>
            <span data-test="result-edge">edge #{{ entry.edge_id }}</span>
            <span v-if="entry.edge_kind" data-test="result-edge-kind">{{ entry.edge_kind }}</span>
            <span v-if="entry.flow_direction" data-test="result-flow-direction">{{ entry.flow_direction }}</span>
            <span v-if="entry.quantity_sign" data-test="result-quantity-sign">{{ entry.quantity_sign }}</span>
            <span v-if="entry.replayed" class="doc-flow-preview-panel__replayed">重放</span>
          </div>
        </div>
        <button
          type="button"
          data-test="result-trace-btn"
          @click="traceGroup(group)"
        >追溯</button>
        <div v-if="traceByGroup[group.key]" class="doc-flow-preview-panel__trace" data-test="trace-result">
          <div v-if="traceByGroup[group.key].loading" data-test="trace-loading">追溯加载中...</div>
          <template v-else>
            <div
              v-for="item in (traceByGroup[group.key].items || [])"
              :key="item.id"
              data-test="trace-target"
            >
              <template v-if="item.error">
                目标 #{{ item.id }}：{{ errorMessage(item.error) }}
              </template>
              <template v-else>
                目标 #{{ item.id }}：上游 {{ item.data?.upstream?.items?.length ?? 0 }} 条 /
                下游 {{ item.data?.downstream?.items?.length ?? 0 }} 条
              </template>
            </div>
            <template v-if="!traceByGroup[group.key].items?.length && traceByGroup[group.key].error">
              {{ errorMessage(traceByGroup[group.key].error) }}
            </template>
          </template>
        </div>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import {
  deriveDocuments, runSimulate, traceDocuments
} from '@/services/domain/X1/docFlowService'
import { errorFixHint, errorMessage } from './deriveGuards'

const props = defineProps({
  rule: { type: Object, required: true },
  payload: { type: Object, default: null },
  simulation: { type: Object, default: null },
  issues: { type: Array, default: () => [] },
  disabledReason: { type: String, default: '' },
  loading: { type: Boolean, default: false }
})

const emit = defineEmits(['done', 'failure', 'previewed'])

const previewSimulation = ref(null)
const previewing = ref(false)
const submitting = ref(false)
const result = ref(null)
const error = ref(null)
const failureLocation = ref(null)
const needRepreview = ref(false)
const traceByGroup = reactive({})

const activeSimulation = computed(() => previewSimulation.value || props.simulation)
const summary = computed(() => activeSimulation.value?.summary || {})

const blockingIssues = computed(() => {
  const list = []
  const sim = activeSimulation.value
  for (const issue of (sim?.issues || [])) list.push(issue)
  for (const preview of (sim?.previews || [])) {
    for (const issue of (preview?.issues || [])) list.push(issue)
  }
  for (const issue of (props.issues || [])) list.push(issue)
  const seen = new Set()
  const deduped = []
  for (const issue of list) {
    if (!issue || issue.severity === 'warning' || issue.severity === 'info') continue
    const key = [
      issue.code || '', issue.path || '', issue.message || ''
    ].join('|')
    if (seen.has(key)) continue
    seen.add(key)
    deduped.push(issue)
  }
  return deduped
})

const noIncludedGroup = computed(() => {
  if (!activeSimulation.value) return false
  return Number(summary.value.included_group_count ?? 0) === 0
})

const hasSources = computed(() => (props.payload?.sources || []).length > 0)

const submitDisabled = computed(() => {
  return submitting.value
    || previewing.value
    || props.loading
    || !hasSources.value
    || !props.payload
    || !!props.disabledReason
    || blockingIssues.value.length > 0
    || noIncludedGroup.value
    || needRepreview.value
})

const submitLabel = computed(() => {
  if (needRepreview.value) return '请重新预览'
  const s = summary.value || {}
  const groups = s.included_group_count ?? 0
  const rows = s.included_row_count ?? 0
  const qty = s.quantity_total ?? 0
  return `确认生成（${groups} 组 / ${rows} 行 / 数量 ${qty}）`
})

const totals = computed(() => result.value?.totals || {})

function clonePayload() {
  if (!props.payload) return null
  return JSON.parse(JSON.stringify(props.payload))
}

function isConflict(err) {
  const status = Number(err?.status ?? err?.httpStatus ?? 0)
  if (status === 409) return true
  const code = String(err?.code || '')
  return /CONFLICT|CONCURRENT|STALE/.test(code)
}

async function refreshPreview() {
  const sent = clonePayload()
  if (!sent) return
  previewing.value = true
  error.value = null
  failureLocation.value = null
  result.value = null
  for (const key of Object.keys(traceByGroup)) delete traceByGroup[key]
  try {
    const data = await runSimulate(sent)
    previewSimulation.value = data || null
    needRepreview.value = false
    emit('previewed', data)
  } catch (err) {
    previewSimulation.value = null
    result.value = null
    error.value = err
  } finally {
    previewing.value = false
  }
}

function extractLocation(err) {
  const details = err?.details || err?.responseData?.details || {}
  return {
    group_key: details.group_key ?? '',
    row: details.row ?? null,
    field: details.field ?? '',
    issues: details.issues || []
  }
}

async function submit() {
  if (submitDisabled.value) return
  const sent = clonePayload()
  submitting.value = true
  error.value = null
  failureLocation.value = null
  try {
    const data = await deriveDocuments(sent)
    result.value = data || null
    needRepreview.value = false
    emit('done', { rule_id: props.rule?.rule_id, payload: sent, result: data || null })
  } catch (err) {
    error.value = err
    failureLocation.value = extractLocation(err)
    if (isConflict(err)) needRepreview.value = true
    emit('failure', {
      rule_id: props.rule?.rule_id,
      payload: sent,
      error: err,
      location: failureLocation.value
    })
  } finally {
    submitting.value = false
  }
}

const resultGroups = computed(() => {
  const res = result.value
  if (!res) return []
  const entries = [
    ...(res.created || []).map((entry) => ({ ...entry, replayed: false })),
    ...(res.replayed || []).map((entry) => ({ ...entry, replayed: true }))
  ]
  const groups = []
  const covered = new Set()
  for (const simGroup of (activeSimulation.value?.groups || [])) {
    const ids = new Set((simGroup.source_ids || []).map((id) => String(id)))
    const matched = entries.filter((entry) => ids.has(String(entry.source_id)))
    if (!matched.length) continue
    matched.forEach((entry) => covered.add(entry))
    groups.push({
      key: String(simGroup.group_key),
      group_key: simGroup.group_key,
      entries: matched
    })
  }
  const leftovers = entries.filter((entry) => !covered.has(entry))
  if (leftovers.length) {
    groups.push({ key: '__flat', group_key: '', entries: leftovers })
  }
  return groups
})

async function traceGroup(group) {
  const key = group.key
  const entryIds = (group.entries || [])
    .map((entry) => entry.target_id)
    .filter((id) => id !== undefined && id !== null && id !== '')
  const fallbackIds = result.value?.target?.ids || []
  const rawTargetIds = entryIds.length ? entryIds : fallbackIds
  const seen = new Set()
  const targets = []
  for (const id of rawTargetIds) {
    const key = String(id)
    if (seen.has(key)) continue
    seen.add(key)
    targets.push({ key, id })
  }
  const bo = result.value?.target?.bo || props.rule?.target_bo
  if (!targets.length || typeof traceDocuments !== 'function') return
  traceByGroup[key] = { loading: true, data: null, items: [], error: null }
  const items = await Promise.all(targets.map(async (target) => {
    try {
      const data = await traceDocuments({ bo, id: target.id })
      return { id: target.key, data: data || null, error: null }
    } catch (err) {
      return { id: target.key, data: null, error: err }
    }
  }))
  const firstError = items.find((item) => item.error)?.error || null
  const allFailed = items.length > 0 && items.every((item) => item.error)
  traceByGroup[key] = {
    loading: false,
    data: items.find((item) => item.data)?.data || null,
    items,
    error: allFailed ? firstError : null
  }
}

watch(
  () => props.payload,
  () => {
    previewSimulation.value = null
    needRepreview.value = false
    error.value = null
    failureLocation.value = null
    result.value = null
    for (const key of Object.keys(traceByGroup)) delete traceByGroup[key]
  },
  { deep: true }
)
</script>

<style scoped lang="scss">
.doc-flow-preview-panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 12px;
}

.doc-flow-preview-panel__loading {
  color: var(--color-text-tertiary);
}

.doc-flow-preview-panel__issues,
.doc-flow-preview-panel__error {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--color-danger-light, #fef0f0);
  color: var(--color-danger, #d03050);
}

.doc-flow-preview-panel__blocked,
.doc-flow-preview-panel__reason {
  color: var(--color-warning, #b88230);
}

.doc-flow-preview-panel__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.doc-flow-preview-panel__result {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 6px 8px;
  border: 1px solid var(--color-border-light, #e5e7eb);
  border-radius: 6px;
}

.doc-flow-preview-panel__result-group {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 4px 0;
  border-top: 1px dashed var(--color-border-light, #e5e7eb);
}

.doc-flow-preview-panel__result-line {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.doc-flow-preview-panel__replayed {
  color: var(--color-text-tertiary);
}
</style>
