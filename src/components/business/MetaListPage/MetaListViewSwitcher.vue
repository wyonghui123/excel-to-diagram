<template>
  <div v-if="modes.length > 1" class="list-view-switcher" data-test="list-view-switcher">
    <span class="list-view-switcher__label">Display As</span>
    <el-radio-group
      :model-value="modelValue"
      size="small"
      @update:model-value="onChange"
    >
      <el-radio-button
        v-for="mode in modes"
        :key="mode"
        :value="mode"
        :data-test="`list-view-mode-${mode}`"
      >
        {{ LIST_VIEW_LABELS[mode] || mode }}
      </el-radio-button>
    </el-radio-group>
  </div>
</template>

<script setup>
/**
 * MetaListViewSwitcher - 列表呈现模式切换（Display As）
 *
 * [B2 §5.3 ②③ 2026-12-14] 仅当对象声明 views.enabled.length > 1 时由父组件挂载；
 * 未声明 views 的对象不会渲染本组件（DOM 零变化）。
 */
import { LIST_VIEW_LABELS } from '@/services/meta/listViewService'

defineOptions({ name: 'MetaListViewSwitcher' })

defineProps({
  modes: { type: Array, default: () => [] },
  modelValue: { type: String, default: 'table' }
})

const emit = defineEmits(['update:modelValue'])

function onChange(value) {
  emit('update:modelValue', value)
}
</script>

<style scoped>
.list-view-switcher {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: var(--spacing-sm);
  padding: var(--spacing-xs) var(--spacing-md);
  border-bottom: 1px solid var(--color-border-light, #ebeef5);
  background: var(--color-bg-container);
}

.list-view-switcher__label {
  font-size: var(--font-size-sm);
  color: var(--color-text-tertiary);
}
</style>
