<template>
  <div class="signature-event-timeline">
    <el-empty v-if="!events.length" description="暂无事件" :image-size="60" />
    <el-timeline v-else>
      <el-timeline-item
        v-for="event in events"
        :key="event.id"
        :timestamp="formatCell(timeColumn, event.occurred_at)"
        placement="top"
      >
        <div class="event-head">
          <el-tag
            v-if="typeColumn && hasOptions(typeColumn)"
            :type="optionBadgeType(typeColumn.enum_values, event.event_type, typeColumn.badge_colors)"
            size="small"
            disable-transitions
          >
            {{ optionLabel(typeColumn.enum_values, event.event_type) }}
          </el-tag>
          <el-tag
            v-if="sourceColumn && hasOptions(sourceColumn)"
            :type="optionBadgeType(sourceColumn.enum_values, event.source, sourceColumn.badge_colors)"
            size="small"
            effect="plain"
            disable-transitions
          >
            {{ optionLabel(sourceColumn.enum_values, event.source) }}
          </el-tag>
          <span class="event-operator">{{ event.operator || '-' }}</span>
          <span class="event-hash" :title="event.event_hash || ''">
            {{ shortHash(event.event_hash) }}
          </span>
        </div>
        <div v-if="payloadText(event)" class="event-payload">{{ payloadText(event) }}</div>
      </el-timeline-item>
    </el-timeline>
  </div>
</template>

<script setup>
/**
 * 事件时间线：类型/来源标签来自 signature_event 的 ui-meta 列，
 * 事件本身是后端事件溯源真源，前端不推导状态。
 */
import { computed } from 'vue'
import { formatCell, hasOptions, optionBadgeType, optionLabel } from '../columnUtils'

const props = defineProps({
  events: { type: Array, default: () => [] },
  columns: { type: Array, default: () => [] }
})

function columnOf(field) {
  return (props.columns || []).find((column) => column.field === field) || null
}

const timeColumn = computed(() => columnOf('occurred_at'))
const typeColumn = computed(() => columnOf('event_type'))
const sourceColumn = computed(() => columnOf('source'))

function shortHash(hash) {
  return hash ? String(hash).slice(0, 10) : ''
}

function payloadText(event) {
  const payload = event.payload ?? event.payload_json
  if (!payload) return ''
  try {
    const text = typeof payload === 'string' ? payload : JSON.stringify(payload)
    return text.length > 240 ? `${text.slice(0, 240)}…` : text
  } catch {
    return ''
  }
}
</script>

<style scoped>
.event-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.event-operator {
  font-weight: 500;
}
.event-hash {
  color: var(--el-text-color-secondary);
  font-family: var(--el-font-family-mono, monospace);
  font-size: 12px;
}
.event-payload {
  margin-top: 6px;
  color: var(--el-text-color-regular);
  font-size: 12px;
  word-break: break-all;
}
</style>