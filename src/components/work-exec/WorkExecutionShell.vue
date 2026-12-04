<template>
  <div class="exec">
    <p v-if="error" class="exec__error">
      {{ error.message }}
      <button type="button" @click="$emit('back')">返回列表</button>
    </p>

    <template v-else-if="work">
      <slot name="banner" />

      <section class="exec__card">
        <div class="exec__head">
          <strong>{{ task && task.code ? task.code : taskId }}</strong>
          <span class="exec__head-right">
            <span class="exec__status">{{ statusText }}</span>
            <button
              v-if="capabilities && capabilities.can_report_exception"
              type="button"
              class="exec__exception"
              @click="$emit('exception')"
            >异常</button>
          </span>
        </div>
        <h2 class="exec__title">{{ task && task.title }}</h2>
        <div class="exec__grid">
          <slot name="header-fields" />
        </div>
      </section>

      <slot name="notice" />

      <template v-if="operable">
        <WorkScanStep
          v-if="step"
          :title="step.title"
          :expected="step.expected"
          :status="stepStatus"
          :value="evidence[step.key] || ''"
          @rescan="$emit('rescan')"
        >
          <slot name="scan-input" :step-index="stepIndex" :step-count="stepCount" />
        </WorkScanStep>

        <slot v-else name="confirm-form" :submitting="submitting" :confirm="onConfirm" />
      </template>

      <slot v-else name="terminal" />

      <slot name="exception-form" />
    </template>

    <p v-else class="exec__loading">加载中…</p>

    <div v-if="locked" class="exec__lock" @click="$emit('unlock')">
      <p>已锁定</p>
      <span>点击解锁继续作业</span>
    </div>
  </div>
</template>

<script setup>
/**
 * WorkExecutionShell - 作业执行通用壳（头部卡 + 步骤区 + 确认区 + 异常入口 + 锁定层）。
 *
 * 不含任何业务字段：头部字段走 header-fields slot，确认表单走 confirm-form slot，
 * 异常表单走 exception-form slot。capabilities 只表达按钮可用性，非安全边界。
 */
import { computed } from 'vue'
import WorkScanStep from './WorkScanStep.vue'

const props = defineProps({
  taskId: { type: String, default: '' },
  task: { type: Object, default: null },
  work: { type: Object, default: null },
  capabilities: { type: Object, default: () => ({}) },
  statusLabels: { type: Object, default: () => ({}) },
  step: { type: Object, default: null },
  stepIndex: { type: Number, default: 0 },
  stepCount: { type: Number, default: 0 },
  stepStatus: { type: String, default: 'idle' },
  evidence: { type: Object, default: () => ({}) },
  operable: { type: Boolean, default: false },
  locked: { type: Boolean, default: false },
  submitting: { type: Boolean, default: false },
  error: { type: Object, default: null }
})
const emit = defineEmits(['back', 'rescan', 'exception', 'unlock', 'confirm'])

const statusText = computed(() => {
  const status = props.task && props.task.status
  return props.statusLabels[status] || status || ''
})

function onConfirm() {
  emit('confirm')
}
</script>

<style scoped>
.exec { display: flex; flex-direction: column; gap: 12px; font-size: var(--rf-font-size, 15px); }

.exec__error {
  padding: 14px;
  border-radius: 10px;
  background: #fef0f0;
  color: #f56c6c;
  font-size: 15px;
}

.exec__error button {
  display: block;
  margin-top: 10px;
  min-height: 44px;
  width: 100%;
  border: none;
  border-radius: 8px;
  background: #f56c6c;
  color: #fff;
}

.exec__card {
  background: #fff;
  border-radius: 12px;
  padding: 14px;
  box-shadow: 0 1px 6px rgba(0, 0, 0, 0.08);
}

.exec__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 16px;
}

.exec__head-right { display: flex; align-items: center; gap: 10px; }

.exec__status { color: #409eff; font-size: 14px; }

.exec__title { margin: 8px 0 10px; font-size: 16px; }

.exec__grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px 12px;
  font-size: 13px;
}

.exec__grid :slotted(div) { display: flex; flex-direction: column; gap: 2px; }
.exec__grid :slotted(span) { color: #909399; }
.exec__grid :slotted(b) { color: #303133; font-weight: 500; word-break: break-all; }

/* T12 终端 Profile：单屏字段 4/5/6，由 MobileLayout 上的 data-rf-profile 驱动。 */
[data-rf-profile='pda'] .exec__grid :slotted(div):nth-child(n+5) { display: none; }
[data-rf-profile='tablet'] .exec__grid :slotted(div):nth-child(n+6) { display: none; }
[data-rf-profile='desktop'] .exec__grid :slotted(div):nth-child(n+7) { display: none; }

.exec__exception {
  min-height: 44px;
  padding: 0 14px;
  border: 1px solid #f56c6c;
  border-radius: 8px;
  background: #fff;
  color: #f56c6c;
  font-size: 14px;
}

.exec__loading { text-align: center; color: #909399; padding: 60px 0; }

.exec__lock {
  position: fixed;
  inset: 0;
  z-index: 200;
  background: rgba(20, 28, 38, 0.92);
  color: #fff;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
}

.exec__lock p { margin: 0; font-size: 22px; }
.exec__lock span { font-size: 15px; opacity: 0.8; }
</style>
