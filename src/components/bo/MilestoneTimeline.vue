<template>
  <div v-if="data" class="milestone-timeline" :class="{ 'is-terminal': isTerminal }">
    <div class="milestone-timeline__header">
      <span class="milestone-timeline__title">交付里程碑</span>
      <el-tag v-if="data.direction" size="small" type="info">
        {{ directionLabel }}
      </el-tag>
    </div>

    <el-timeline>
      <el-timeline-item
        v-for="node in data.milestones"
        :key="node.code"
        :timestamp="node.at || ''"
        :type="node.reached ? 'primary' : 'info'"
        :hollow="!node.reached"
        :class="nodeClass(node)"
      >
        <div class="milestone-timeline__node">
          <span class="milestone-timeline__label">{{ node.label }}</span>
          <el-tag
            v-if="!node.applicable"
            size="small"
            type="info"
            effect="plain"
          >
            该类型未启用
          </el-tag>
          <el-tag v-else-if="node.reached" size="small" type="success" effect="plain">
            已达成
          </el-tag>
          <el-tag v-else size="small" type="info" effect="plain">待完成</el-tag>
        </div>
      </el-timeline-item>
    </el-timeline>

    <div v-if="showActions && (data.available_actions || []).length" class="milestone-timeline__actions">
      <el-button
        v-for="action in data.available_actions"
        :key="action.id"
        size="small"
        :type="action.confirm ? 'warning' : 'primary'"
        plain
        @click="$emit('action', action)"
      >
        {{ action.label }}
      </el-button>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import boService from '@/services/meta/boService'

defineOptions({ name: 'MilestoneTimeline' })

const props = defineProps({
  objectType: { type: String, required: true },
  objectId: { type: [String, Number], required: true },
  showActions: { type: Boolean, default: false }
})

defineEmits(['action'])

const data = ref(null)

const directionLabel = computed(() => ({
  outbound: '出站',
  inbound: '入站',
  internal: '内部'
}[data.value?.direction] || data.value?.direction || ''))

const isTerminal = computed(() => ['reversed', 'cancelled'].includes(data.value?.status))

function nodeClass(node) {
  return {
    'is-current': data.value?.status === node.code,
    'is-applicable-false': !node.applicable
  }
}

async function load() {
  if (!props.objectType || props.objectId === undefined || props.objectId === null) {
    data.value = null
    return
  }
  const result = await boService.getDeliveryMilestones(props.objectType, props.objectId)
  data.value = result?.success ? result.data : null
}

watch(() => [props.objectType, props.objectId], load, { immediate: true })
</script>

<style scoped>
.milestone-timeline {
  padding: 12px 16px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: var(--el-border-radius-base);
  background: var(--el-bg-color);
}

.milestone-timeline.is-terminal {
  opacity: 0.65;
}

.milestone-timeline__header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

.milestone-timeline__title {
  font-size: 14px;
  font-weight: 600;
}

.milestone-timeline__node {
  display: flex;
  align-items: center;
  gap: 8px;
}

.milestone-timeline__label {
  font-size: 13px;
}

.milestone-timeline :deep(.is-current .milestone-timeline__label) {
  font-weight: 600;
  color: var(--el-color-primary);
}

.milestone-timeline :deep(.is-applicable-false) {
  color: var(--el-text-color-disabled);
}

.milestone-timeline__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}
</style>
