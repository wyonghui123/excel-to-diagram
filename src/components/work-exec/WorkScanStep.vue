<template>
  <section class="scan-step" :class="`scan-step--${status}`">
    <header class="scan-step__head">
      <div>
        <h3 class="scan-step__title">{{ title }}</h3>
        <p v-if="expected" class="scan-step__expected">应为：{{ expected }}</p>
      </div>
      <span class="scan-step__badge">{{ statusText }}</span>
    </header>

    <div class="scan-step__body">
      <slot />
    </div>

    <footer class="scan-step__foot">
      <span v-if="value" class="scan-step__value">已扫：{{ value }}</span>
      <button type="button" class="scan-step__rescan" :disabled="disabled" @click="$emit('rescan')">
        重扫
      </button>
    </footer>
  </section>
</template>

<script setup>
/**
 * WorkScanStep - 单步扫码卡片（一屏一步）。
 * 状态：idle（待扫）/ ok（本地匹配）/ error（本地不符，仍以服务端为准）。
 */
import { computed } from 'vue'

const props = defineProps({
  title: { type: String, required: true },
  expected: { type: String, default: '' },
  status: { type: String, default: 'idle' }, // idle | ok | error
  disabled: { type: Boolean, default: false },
  value: { type: String, default: '' }
})
defineEmits(['rescan', 'manual'])

const statusText = computed(() => ({
  idle: '待扫',
  ok: '匹配',
  error: '不符'
}[props.status] || '待扫'))
</script>

<style scoped>
.scan-step {
  background: #fff;
  border-radius: 12px;
  padding: 16px;
  border: 2px solid transparent;
  box-shadow: 0 1px 6px rgba(0, 0, 0, 0.08);
}

.scan-step--ok { border-color: #67c23a; }
.scan-step--error { border-color: #f56c6c; }

.scan-step__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.scan-step__title {
  margin: 0;
  font-size: 18px;
  color: #303133;
}

.scan-step__expected {
  margin: 4px 0 0;
  font-size: 14px;
  color: #606266;
  word-break: break-all;
}

.scan-step__badge {
  flex: none;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 13px;
  background: #f0f2f5;
  color: #909399;
}

.scan-step--ok .scan-step__badge { background: #f0f9eb; color: #67c23a; }
.scan-step--error .scan-step__badge { background: #fef0f0; color: #f56c6c; }

.scan-step__body { margin-top: 12px; }

.scan-step__foot {
  margin-top: 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.scan-step__value {
  font-size: 14px;
  color: #606266;
  word-break: break-all;
}

.scan-step__rescan {
  min-height: 44px;
  padding: 0 16px;
  border: 1px solid #dcdfe6;
  border-radius: 8px;
  background: #fff;
  font-size: 15px;
}
</style>
