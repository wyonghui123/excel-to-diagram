<template>
  <div class="analytics-kpi">
    <div v-for="item in items" :key="item.id" class="analytics-kpi__card">
      <div class="analytics-kpi__label">{{ item.label }}</div>
      <div class="analytics-kpi__value">{{ item.value }}</div>
    </div>
  </div>
</template>

<script setup>
defineProps({
  /** [{ id, label, value }]，value 已按 measure.format 格式化 */
  items: { type: Array, default: () => [] },
})
</script>

<style scoped>
.analytics-kpi {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: var(--spacing-md, 12px);
}

.analytics-kpi__card {
  padding: var(--spacing-md, 12px) var(--spacing-lg, 16px);
  background: var(--color-bg-container, #fff);
  border: var(--border-width-thin, 1px) solid var(--color-border, #e5e7eb);
  border-radius: var(--radius-md, 8px);
}

.analytics-kpi__label {
  font-size: 12px;
  color: var(--color-text-secondary, #6b7280);
  line-height: 1.4;
}

.analytics-kpi__value {
  margin-top: 4px;
  font-size: 20px;
  font-weight: 600;
  color: var(--color-text-primary, #111827);
  font-variant-numeric: tabular-nums;
}
</style>