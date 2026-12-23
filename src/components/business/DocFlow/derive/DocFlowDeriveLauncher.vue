<template>
  <div class="doc-flow-launcher">
    <template v-if="entryVisible">
      <AppButton
        data-test="doc-flow-launcher-btn"
        :variant="variant"
        :size="size"
        :disabled="entryDisabled"
        @click="open"
      >
        {{ label }}
      </AppButton>
      <span
        v-if="entryBlockedReason"
        class="doc-flow-launcher__reason"
        data-test="launcher-blocked-reason"
      >{{ entryBlockedReason }}</span>
    </template>

    <div v-if="showEntry && error" class="doc-flow-launcher__error" data-test="launcher-error">
      <span data-test="launcher-error-message">{{ errorMessage(error) }}</span>
      <span v-if="errorFixHint(error)" data-test="fix-hint">{{ errorFixHint(error) }}</span>
    </div>

    <AppModal
      v-model="visible"
      :title="modalTitle"
      width="1100px"
    >
      <DocFlowWorkbench
        :rules="applicableRules"
        :direction="direction"
        :object-type="objectType"
        :target-id="targetId"
        :target-data="targetData"
        :selected-ids="selectedIds"
        :preset-rule-id="presetRuleId"
        :loading="loading"
        :error="error"
        @done="$emit('done', $event)"
      />
      <template #footer>
        <AppButton variant="secondary" data-test="launcher-close" @click="close">取消</AppButton>
      </template>
    </AppModal>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { AppButton } from '@/components/ui/AppButton'
import { AppModal } from '@/components/ui/AppModal'
import DocFlowWorkbench from './DocFlowWorkbench.vue'
import { useEffectiveRules } from './useEffectiveRules'
import {
  errorFixHint, errorMessage, resolveBlockedReason, supportsDirection
} from './deriveGuards'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  direction: { type: String, default: 'push' },
  objectType: { type: String, default: '' },
  sourceBo: { type: String, default: '' },
  targetBo: { type: String, default: '' },
  targetId: { type: [String, Number], default: '' },
  targetData: { type: Object, default: null },
  targetSaved: { type: Boolean, default: true },
  targetDirty: { type: Boolean, default: false },
  disabledReason: { type: String, default: '' },
  selectedIds: { type: Array, default: () => [] },
  presetRuleId: { type: String, default: '' },
  showEntry: { type: Boolean, default: false },
  label: { type: String, default: '单据流' },
  variant: { type: String, default: 'primary' },
  size: { type: String, default: 'sm' }
})

const emit = defineEmits(['update:modelValue', 'rules-change', 'done'])

function effectiveParams() {
  if (props.direction === 'push') {
    return { source_bo: props.sourceBo || props.objectType }
  }
  return { target_bo: props.targetBo || props.objectType }
}

const { rules, loading, error, reload } = useEffectiveRules(() => effectiveParams())

watch(
  () => [props.direction, props.objectType, props.sourceBo, props.targetBo],
  () => { reload() }
)

const applicableRules = computed(() => (rules.value || [])
  .filter((rule) => supportsDirection(rule, props.direction)))

watch(
  applicableRules,
  (value) => { emit('rules-change', value) },
  { immediate: true }
)

const unsavedReason = computed(() => {
  if (props.direction !== 'append') return ''
  if (props.targetSaved === false || props.targetDirty) {
    return '当前单据未保存，保存后才能追加'
  }
  if (props.targetId === '' || props.targetId === null || props.targetId === undefined) {
    return '当前单据未保存，保存后才能追加'
  }
  return ''
})

const blockedRuleReason = computed(() => {
  if (!applicableRules.value.length) return ''
  const reasons = applicableRules.value.map((rule) => resolveBlockedReason(rule, props.direction))
  if (reasons.every(Boolean)) return reasons[0]
  return ''
})

const entryVisible = computed(() => props.showEntry && (
  loading.value || !!error.value || applicableRules.value.length > 0
))

const entryDisabled = computed(() => loading.value
  || !!error.value
  || !!props.disabledReason
  || !!unsavedReason.value
  || !!blockedRuleReason.value
  || !applicableRules.value.length)

const entryBlockedReason = computed(() => {
  if (props.disabledReason) return props.disabledReason
  if (unsavedReason.value) return unsavedReason.value
  if (loading.value || error.value) return ''
  return blockedRuleReason.value
})

// 支持受控（v-model）与非受控（仅传 show-entry，如详情页 append 入口）两种用法
const internalVisible = ref(false)
const visible = computed({
  get: () => props.modelValue || internalVisible.value,
  set: (value) => {
    internalVisible.value = value
    emit('update:modelValue', value)
  }
})

const modalTitle = computed(() => {
  if (props.direction === 'append') return '追加/拉上游'
  if (props.direction === 'pull') return '从上游拉单'
  return '生成下游单据'
})

function open() {
  if (entryDisabled.value) return
  visible.value = true
}

function close() {
  visible.value = false
}

defineExpose({ open, close, rules: applicableRules })
</script>

<style scoped lang="scss">
.doc-flow-launcher {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.doc-flow-launcher__reason {
  font-size: 12px;
  color: var(--color-text-tertiary);
}

.doc-flow-launcher__error {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--color-danger-light, #fef0f0);
  color: var(--color-danger, #d03050);
  font-size: 12px;
}
</style>
