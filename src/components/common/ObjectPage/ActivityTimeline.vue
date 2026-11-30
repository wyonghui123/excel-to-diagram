<template>
  <div v-loading="loading" class="activity-timeline">
    <!-- [CAP-27 2026-11-30] 留言输入区：仅展示，提交交父组件 -->
    <div v-if="canWrite" class="activity-compose">
      <el-input
        v-model="noteText"
        type="textarea"
        :rows="2"
        placeholder="输入留言（补充说明 / 驳回原因 / 追问）"
      />
      <div class="activity-compose-actions">
        <el-button
          type="primary"
          size="small"
          :disabled="!noteText.trim() || submitting"
          @click="submit"
        >发布留言</el-button>
      </div>
    </div>
    <el-timeline v-if="items.length">
      <el-timeline-item
        v-for="(item, index) in items"
        :key="index"
        :timestamp="item.at"
        placement="top"
      >
        <div class="activity-title">
          <el-tag v-if="item.source === 'task'" size="small" type="warning">任务</el-tag>
          <el-tag v-else-if="item.source === 'log' && item.kind === 'note'" size="small" type="info">留言</el-tag>
          <el-tag v-else-if="item.kind === 'activity'" size="small" type="success">活动</el-tag>
          <span>{{ item.title }}</span>
          <el-button
            v-if="showComplete(item)"
            class="activity-complete"
            link
            type="primary"
            size="small"
            @click="emit('complete', item.entry_id)"
          >完成</el-button>
        </div>
        <div v-if="item.detail" class="activity-detail">{{ item.detail }}</div>
        <div class="activity-actor">{{ item.actor }}</div>
      </el-timeline-item>
    </el-timeline>
    <el-empty v-else-if="!loading" description="暂无活动" :image-size="40" />
  </div>
</template>

<script setup>
/**
 * [K10e 2026-11-20] 通用活动时间线（平台组件，不认 object_type）。
 * 数据来自后端 /bo/<type>/<id>/activities（审计 + 任务事件 + 人工留言/活动合并）。
 * [CAP-27 2026-11-30] 只负责展示与收集输入，读写请求由父组件完成。
 */
import { computed, ref, nextTick } from 'vue'

const props = defineProps({
  items: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  objectType: { type: [String, Number], default: null },
  objectId: { type: [String, Number], default: null },
  allowNote: { type: Boolean, default: false }
})

const emit = defineEmits(['note', 'complete'])

const noteText = ref('')
const submitting = ref(false)

const canWrite = computed(() => !!props.allowNote && !!props.objectType && props.objectId != null)

function showComplete(item) {
  return props.allowNote && item.kind === 'activity' && item.status === 'open'
}

async function submit() {
  const text = noteText.value.trim()
  if (!text || submitting.value) return
  submitting.value = true
  emit('note', text)
  noteText.value = ''
  await nextTick()
  submitting.value = false
}
</script>

<style scoped>
.activity-timeline {
  padding: var(--spacing-sm) 0;
  min-height: 120px;
}
.activity-compose {
  margin-bottom: var(--spacing-sm);
}
.activity-compose-actions {
  margin-top: var(--spacing-xs);
  text-align: right;
}
.activity-title {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
  color: var(--text-primary);
}
.activity-complete {
  margin-left: auto;
}
.activity-detail {
  margin-top: 2px;
  color: var(--text-secondary);
  font-size: var(--font-size-sm);
}
.activity-actor {
  margin-top: 2px;
  color: var(--text-placeholder);
  font-size: var(--font-size-xs);
}
</style>
