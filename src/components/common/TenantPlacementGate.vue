<template>
  <el-tooltip
    :disabled="enabled"
    content="该应用未在当前实例开通"
    placement="top"
    effect="dark"
  >
    <span
      class="tenant-placement-gate"
      :class="{ 'is-disabled': !enabled }"
      :aria-disabled="!enabled"
      @click.capture="handleClick"
    >
      <slot />
    </span>
  </el-tooltip>
</template>

<script setup>
/**
 * TenantPlacementGate - 应用放置未就绪时的入口置灰包装（租户模型 P2 / T2.6）
 *
 * 依赖 T4.10 的放置数据，本期只提供组件与静态文案：
 *   <TenantPlacementGate :enabled="placementReady">入口</TenantPlacementGate>
 * 未就绪时：入口置灰 + 悬浮文案「该应用未在当前实例开通」并拦截点击。
 */
const props = defineProps({
  enabled: {
    type: Boolean,
    default: true
  }
})

function handleClick(event) {
  if (props.enabled) return
  event.preventDefault()
  event.stopPropagation()
}
</script>

<style scoped>
.tenant-placement-gate {
  display: inline-flex;
  align-items: center;
}

.tenant-placement-gate.is-disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.tenant-placement-gate.is-disabled :deep(*) {
  pointer-events: none;
}
</style>
