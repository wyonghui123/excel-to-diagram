<template>
  <div class="doc-flow-rule-picker" data-test="rule-picker">
    <div v-if="!rules.length" class="doc-flow-rule-picker__empty" data-test="rule-picker-empty">
      暂无可用的单据流规则
    </div>
    <label
      v-for="rule in decoratedRules"
      :key="rule.rule_id"
      class="doc-flow-rule-picker__item"
      :class="{ 'is-blocked': !!rule.blockedReason }"
      :data-rule="rule.rule_id"
    >
      <input
        type="checkbox"
        :data-test="`rule-checkbox-${rule.rule_id}`"
        :checked="selectedIds.includes(rule.rule_id)"
        :disabled="!!rule.blockedReason"
        @change="onToggle(rule.rule_id, $event)"
      >
      <span class="doc-flow-rule-picker__id" data-test="rule-id">{{ rule.rule_id }}</span>
      <span v-if="rule.source_bo || rule.target_bo" class="doc-flow-rule-picker__route">
        {{ rule.source_bo }} → {{ rule.target_bo }}
      </span>
      <span v-if="rule.flow_direction" class="doc-flow-rule-picker__direction" data-test="rule-flow-direction">
        {{ rule.flow_direction }}
      </span>
      <span
        v-if="rule.blockedReason"
        class="doc-flow-rule-picker__reason"
        :data-test="`rule-blocked-${rule.rule_id}`"
      >
        {{ rule.blockedReason }}
      </span>
    </label>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { resolveBlockedReason } from './deriveGuards'

const props = defineProps({
  rules: { type: Array, default: () => [] },
  modelValue: { type: Array, default: () => [] },
  direction: { type: String, default: 'push' }
})

const emit = defineEmits(['update:modelValue'])

const selectedIds = computed(() => props.modelValue || [])

const decoratedRules = computed(() => (props.rules || []).map((rule) => ({
  ...rule,
  blockedReason: resolveBlockedReason(rule, props.direction)
})))

function onToggle(ruleId, event) {
  const checked = !!event.target.checked
  const next = new Set(selectedIds.value)
  if (checked) next.add(ruleId)
  else next.delete(ruleId)
  emit('update:modelValue', Array.from(next))
}
</script>

<style scoped lang="scss">
.doc-flow-rule-picker {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.doc-flow-rule-picker__empty {
  color: var(--color-text-tertiary);
  font-size: 13px;
}

.doc-flow-rule-picker__item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border: 1px solid var(--color-border-light, #e5e7eb);
  border-radius: 6px;
  cursor: pointer;

  &.is-blocked {
    color: var(--color-text-tertiary);
    background: var(--color-bg-secondary, #f5f5f5);
    cursor: not-allowed;
  }
}

.doc-flow-rule-picker__id {
  font-weight: 600;
  font-size: 13px;
}

.doc-flow-rule-picker__route,
.doc-flow-rule-picker__direction {
  font-size: 12px;
  color: var(--color-text-secondary);
}

.doc-flow-rule-picker__reason {
  font-size: 12px;
  color: var(--color-danger, #d03050);
}
</style>
