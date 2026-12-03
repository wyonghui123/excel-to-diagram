<template>
  <div v-if="actions.length" class="signature-action-bar">
    <el-button
      v-for="action in actions"
      :key="action.id"
      :size="size"
      :type="buttonType(action.style)"
      :loading="busyAction === action.id"
      :disabled="!!busyAction && busyAction !== action.id"
      @click="handle(action)"
    >
      {{ action.label }}
    </el-button>
  </div>
</template>

<script setup>
/**
 * 动作条：只渲染后端下发的 allowed_actions。
 * 文案 / 是否二次确认 / 样式均由后端 action 元数据决定，组件不判断状态。
 */
import { ElMessageBox } from 'element-plus'

defineProps({
  actions: { type: Array, default: () => [] },
  busyAction: { type: String, default: '' },
  size: { type: String, default: 'small' }
})

const emit = defineEmits(['action'])

const STYLE_MAP = {
  primary: 'primary',
  danger: 'danger',
  default: ''
}

function buttonType(style) {
  return STYLE_MAP[style] ?? ''
}

async function handle(action) {
  if (action.confirm) {
    try {
      await ElMessageBox.confirm(`确认执行「${action.label}」？`, '操作确认', {
        type: 'warning',
        confirmButtonText: '确认',
        cancelButtonText: '取消'
      })
    } catch {
      return
    }
  }
  emit('action', action)
}
</script>

<style scoped>
.signature-action-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
</style>