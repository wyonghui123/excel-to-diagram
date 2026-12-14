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
import { confirmAction } from '@/utils/confirmAction'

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
  const values = {}
  if (action.prompt) {
    // 需要额外输入（如失败原因）：prompt 配置由后端 action 元数据下发
    try {
      const { value } = await ElMessageBox.prompt(
        action.prompt.label || action.label,
        '操作确认',
        {
          type: 'warning',
          confirmButtonText: '确认',
          cancelButtonText: '取消',
          inputPlaceholder: action.prompt.placeholder || '',
          inputValidator: (val) => {
            if (action.prompt.required && !String(val || '').trim()) {
              return `请填写${action.prompt.label || '内容'}`
            }
            return true
          }
        }
      )
      values[action.prompt.field] = String(value || '').trim()
    } catch {
      return
    }
  } else if (action.confirm) {
    const confirmed = await confirmAction({
      message: `确认执行「${action.label}」？`,
      title: '操作确认',
      confirmText: '确认'
    })
    if (!confirmed) return
  }
  emit('action', { ...action, values })
}
</script>

<style scoped>
.signature-action-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
</style>