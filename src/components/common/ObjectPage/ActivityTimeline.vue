<template>
  <div v-loading="loading" class="activity-timeline">
    <el-timeline v-if="items.length">
      <el-timeline-item
        v-for="(item, index) in items"
        :key="index"
        :timestamp="item.at"
        placement="top"
      >
        <div class="activity-title">
          <el-tag v-if="item.source === 'task'" size="small" type="warning">任务</el-tag>
          <span>{{ item.title }}</span>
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
 * 数据来自后端 /bo/<type>/<id>/activities（审计 + 任务事件合并）。
 */
defineProps({
  items: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false }
})
</script>

<style scoped>
.activity-timeline {
  padding: var(--spacing-sm) 0;
  min-height: 120px;
}
.activity-title {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
  color: var(--text-primary);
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
