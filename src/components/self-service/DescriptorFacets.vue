<template>
  <!-- [HCM P1 T14] 元数据驱动的详情分区：分区与字段均来自后端下发的 detail_facets -->
  <div class="descriptor-facets">
    <section v-for="facet in facets" :key="facet.key" class="descriptor-facets__group">
      <div v-if="showLabels && facet.label" class="descriptor-facets__title">{{ facet.label }}</div>
      <el-descriptions :column="columns" border size="small">
        <el-descriptions-item
          v-for="field in facet.fields"
          :key="field.field"
          :label="field.label"
        >
          <el-tag
            v-if="hasOptions(field) && enumLabel(field, cellValue(data, field))"
            :type="enumTagType(field, cellValue(data, field)) || 'info'"
            size="small"
          >
            {{ enumLabel(field, cellValue(data, field)) }}
          </el-tag>
          <span v-else>{{ formatCell(data, field) }}</span>
        </el-descriptions-item>
      </el-descriptions>
    </section>
  </div>
</template>

<script setup>
import {
  cellValue,
  enumLabel,
  enumTagType,
  formatCell,
  hasOptions
} from '@/utils/viewDescriptor'

defineProps({
  facets: { type: Array, default: () => [] },
  data: { type: Object, default: () => ({}) },
  columns: { type: Number, default: 2 },
  showLabels: { type: Boolean, default: true }
})
</script>

<style scoped>
.descriptor-facets {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.descriptor-facets__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-secondary);
  margin-bottom: 6px;
}
</style>