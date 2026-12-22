<template>
  <div class="doc-flow-workbench" data-test="doc-flow-workbench">
    <div v-if="loading" class="doc-flow-workbench__loading" data-test="workbench-loading">
      加载中...
    </div>

    <div v-if="error" class="doc-flow-workbench__error" data-test="workbench-error">
      <span data-test="workbench-error-message">{{ errorMessage(error) }}</span>
      <span v-if="errorFixHint(error)" data-test="fix-hint">{{ errorFixHint(error) }}</span>
    </div>

    <div v-if="direction === 'append'" class="doc-flow-workbench__target" data-test="append-target-header">
      <span>追加目标：{{ objectType }} #{{ targetId }}</span>
    </div>

    <template v-if="!loading">
      <div v-if="!eligibleRules.length" class="doc-flow-workbench__empty" data-test="workbench-empty">
        暂无可用的单据流规则
      </div>
      <template v-else>
        <DocFlowRulePicker
          v-model="selectedRuleIds"
          :rules="eligibleRules"
          :direction="direction"
        />

        <div
          v-if="selectedRules.length > 1"
          class="doc-flow-workbench__cross-tip"
          data-test="cross-rule-batch-tip"
        >
          已选择 {{ selectedRules.length }} 条规则，将按规则分批处理：{{ selectedRules.map((r) => r.rule_id).join('、') }}
        </div>

        <div
          v-if="!selectedRules.length"
          class="doc-flow-workbench__blocked-tip"
          data-test="workbench-blocked-tip"
        >
          当前无可用规则
        </div>

        <section
          v-for="rule in selectedRules"
          :key="rule.rule_id"
          class="doc-flow-workbench__batch"
          data-test="rule-batch"
          :data-rule="rule.rule_id"
        >
          <h5 class="doc-flow-workbench__batch-title" data-test="rule-batch-title">
            {{ rule.rule_id }}
            <span v-if="rule.source_bo || rule.target_bo">{{ rule.source_bo }} → {{ rule.target_bo }}</span>
          </h5>

          <div v-if="direction === 'append'" class="doc-flow-workbench__head" data-test="append-head-fields">
            <label v-for="field in headFieldsOf(rule)" :key="field.field" :data-field="field.field">
              <span>{{ field.label || field.field }}</span>
              <input
                type="text"
                :value="headValue(field)"
                readonly
                :data-test="`head-field-${field.field}`"
              >
            </label>
          </div>

          <DocFlowSourceTable
            :rule="rule"
            :direction="direction"
            :object-type="objectType"
            :target-id="targetId"
            :preselected-ids="preselectedFor(rule)"
            @selection-change="(rows) => onSelectionChange(rule.rule_id, rows)"
          />
        </section>
      </template>
    </template>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import DocFlowRulePicker from './DocFlowRulePicker.vue'
import DocFlowSourceTable from './DocFlowSourceTable.vue'
import {
  errorFixHint, errorMessage, resolveBlockedReason, supportsDirection
} from './deriveGuards'

const props = defineProps({
  rules: { type: Array, default: () => [] },
  direction: { type: String, default: 'push' },
  objectType: { type: String, default: '' },
  targetId: { type: [String, Number], default: '' },
  targetData: { type: Object, default: null },
  selectedIds: { type: Array, default: () => [] },
  presetRuleId: { type: String, default: '' },
  loading: { type: Boolean, default: false },
  error: { type: Object, default: null }
})

const emit = defineEmits(['selection-change'])

const selectedRuleIds = ref([])
const selectionsByRule = ref({})

const eligibleRules = computed(() => (props.rules || [])
  .filter((rule) => supportsDirection(rule, props.direction)))

const selectedRules = computed(() => selectedRuleIds.value
  .map((id) => eligibleRules.value.find((rule) => rule.rule_id === id))
  .filter(Boolean))

function allowedRuleIds() {
  return eligibleRules.value
    .filter((rule) => !resolveBlockedReason(rule, props.direction))
    .map((rule) => rule.rule_id)
}

function syncSelection() {
  const allowed = allowedRuleIds()
  let next = (selectedRuleIds.value || []).filter((id) => allowed.includes(id))
  if (!next.length) {
    if (props.presetRuleId && allowed.includes(props.presetRuleId)) {
      next = [props.presetRuleId]
    } else if (allowed.length) {
      next = [allowed[0]]
    }
  }
  if (next.join(',') !== (selectedRuleIds.value || []).join(',')) {
    selectedRuleIds.value = next
  }
}

watch(
  () => [props.rules, props.presetRuleId, props.direction],
  () => { syncSelection() },
  { immediate: true }
)

function preselectedFor() {
  return props.direction === 'push' ? (props.selectedIds || []) : []
}

function onSelectionChange(ruleId, rows) {
  selectionsByRule.value = { ...selectionsByRule.value, [ruleId]: rows || [] }
  emit('selection-change', { rule_id: ruleId, rows: rows || [] })
}

function headFieldsOf(rule) {
  return rule?.target_fields?.head || []
}

function headValue(field) {
  const key = field?.field
  if (!key || !props.targetData) return ''
  const value = props.targetData[key]
  return value === undefined || value === null ? '' : String(value)
}

defineExpose({ selectionsByRule, selectedRules })
</script>

<style scoped lang="scss">
.doc-flow-workbench {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.doc-flow-workbench__loading,
.doc-flow-workbench__empty,
.doc-flow-workbench__blocked-tip {
  color: var(--color-text-tertiary);
  font-size: 13px;
}

.doc-flow-workbench__error {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--color-danger-light, #fef0f0);
  color: var(--color-danger, #d03050);
  font-size: 12px;
}

.doc-flow-workbench__target {
  font-size: 13px;
  font-weight: 600;
}

.doc-flow-workbench__cross-tip {
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--color-warning-light, #fdf6ec);
  color: var(--color-warning, #b88230);
  font-size: 12px;
}

.doc-flow-workbench__batch {
  border: 1px solid var(--color-border-light, #e5e7eb);
  border-radius: 6px;
  padding: 8px;
}

.doc-flow-workbench__batch-title {
  margin: 0 0 6px;
  font-size: 13px;
  display: flex;
  gap: 8px;
  align-items: baseline;

  span {
    font-size: 12px;
    font-weight: 400;
    color: var(--color-text-secondary);
  }
}

.doc-flow-workbench__head {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
  font-size: 12px;

  label {
    display: flex;
    align-items: center;
    gap: 4px;
  }

  input {
    width: 120px;
    background: var(--color-bg-secondary, #f5f5f5);
  }
}
</style>
