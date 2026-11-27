<template>
  <div class="task-card__top">
    <strong class="task-card__code">{{ code }}</strong>
    <span v-if="priority" class="task-card__priority" :class="`is-${priority.level || ''}`">
      {{ priority.text }}
    </span>
  </div>
  <p class="task-card__title">{{ title }}</p>
  <p v-for="(row, i) in meta" :key="i" class="task-card__meta">
    <span>{{ row.left }}</span>
    <span :class="row.rightClass">{{ row.right }}</span>
  </p>
  <p v-if="qty" class="task-card__qty">
    <template v-for="(part, i) in qty.parts" :key="part.label">
      <span v-if="i > 0" class="sep">/</span>
      {{ part.label }} {{ part.value }}
    </template>
    <span v-if="qty.unit" class="unit">{{ qty.unit }}</span>
  </p>
</template>

<script setup>
/**
 * WorkTaskCard - 列表默认卡片（纯展示，无业务字段）。
 *
 * 视图契约由 adapter.cardView(item) 产出：
 *   { code, title, priority?, meta:[{left,right,rightClass?}], qty?:{parts,unit} }
 */
defineProps({
  code: { type: String, default: '' },
  title: { type: String, default: '' },
  priority: { type: Object, default: null },
  meta: { type: Array, default: () => [] },
  qty: { type: Object, default: null }
})
</script>

<style scoped>
.task-card__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.task-card__code { font-size: 16px; color: #303133; }

.task-card__priority {
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
  background: #f0f2f5;
  color: #909399;
}

.task-card__priority.is-p0 { background: #fef0f0; color: #f56c6c; }
.task-card__priority.is-p1 { background: #fdf6ec; color: #e6a23c; }

.task-card__title { margin: 8px 0 4px; font-size: 15px; color: #303133; }

.task-card__meta {
  margin: 2px 0;
  display: flex;
  justify-content: space-between;
  gap: 10px;
  font-size: 13px;
  color: #606266;
}

.task-card__status { color: #409eff; }

.task-card__qty {
  margin: 8px 0 0;
  font-size: 14px;
  color: #303133;
}

.task-card__qty .sep { color: #c0c4cc; margin: 0 4px; }
.task-card__qty .unit { margin-left: 6px; color: #909399; }
</style>
