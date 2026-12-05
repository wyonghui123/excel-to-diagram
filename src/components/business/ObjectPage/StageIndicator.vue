<template>
  <div v-if="stages.length" class="stage-indicator">
    <el-steps :active="activeIndex" align-center finish-status="success">
      <el-step
        v-for="stage in stages"
        :key="stage.value"
        :title="stage.label"
      />
    </el-steps>
  </div>
  <el-empty v-else description="暂无阶段配置" :image-size="40" />
</template>

<script setup>
/**
 * [K10e 2026-11-20] 通用阶段步进（平台组件，不认 object_type）。
 * 阶段列表与当前值由后端 detail 注入的 stage_info 提供。
 */
import { computed } from 'vue'

const props = defineProps({
  stages: { type: Array, default: () => [] },
  current: { type: String, default: '' }
})

const activeIndex = computed(() => {
  const index = props.stages.findIndex((stage) => stage.value === props.current)
  return index < 0 ? 0 : index
})
</script>

<style scoped>
.stage-indicator {
  padding: var(--spacing-md) 0;
}
</style>
