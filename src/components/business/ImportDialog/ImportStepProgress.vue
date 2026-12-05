<template>
  <!-- 步骤 3: 执行导入（进度展示） -->
  <div class="step-content">
    <div class="import-progress">
      <el-progress
        :percentage="importProgress"
        :stroke-width="10"
        :color="progressColor"
      />
      <p class="import-progress__type" v-if="currentTypeName">
        正在导入 <strong>{{ currentTypeName }}</strong> ({{ currentIndex }}/{{ totalTypes }})
      </p>
      <p class="import-progress__percent">
        已完成 {{ importProgress }}%
      </p>
      <p class="import-progress__hint">
        <em>导入完成后将自动展示详细结果</em>
      </p>
    </div>
  </div>
</template>

<script setup>
defineProps({
  importProgress: {
    type: Number,
    default: 0
  },
  progressColor: {
    type: [String, Function],
    default: ''
  },
  currentTypeName: {
    type: String,
    default: ''
  },
  currentIndex: {
    type: Number,
    default: 0
  },
  totalTypes: {
    type: Number,
    default: 0
  }
})
</script>

<style scoped lang="scss">
.import-progress {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--spacing-md);
  padding: var(--spacing-xl) 0;

  &__type {
    margin: 0;
    font-size: var(--el-font-size-base, 14px);
    color: var(--el-text-color-primary, #303133);

    strong {
      color: var(--yonyou-orange-600, #ea580c);
    }
  }

  &__percent {
    margin: 0;
    font-size: var(--el-font-size-small, 12px);
    color: var(--el-text-color-secondary, #909399);
  }
}

.import-progress__hint {
  margin-top: var(--spacing-md);
  text-align: center;
  color: var(--el-text-color-secondary, #909399);
  font-size: var(--el-font-size-small, 12px);
}
</style>