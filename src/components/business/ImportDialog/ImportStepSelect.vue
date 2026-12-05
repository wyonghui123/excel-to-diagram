<template>
  <!-- 步骤 1: 选择文件 -->
  <div class="step-content">
    <!-- 多类型导入模式：选择导入对象 -->
    <div v-if="multiTypeMode && availableMultiTypes.length > 0" class="multi-type-section">
      <div class="multi-type-section__label">选择导入对象</div>
      <div class="multi-type-section__items">
        <label
          v-for="item in availableMultiTypes"
          :key="item.value"
          class="multi-type-checkbox"
        >
          <input type="checkbox" v-model="selectedTypes" :value="item.value" />
          <span>{{ item.label }}</span>
        </label>
      </div>
    </div>

    <!-- 单类型导入信息 -->
    <div v-else class="import-info">
      <p>导入 <strong>{{ objectTypeName }}</strong> 数据</p>
      <p class="tip">请选择要导入的 Excel 文件，系统将自动校验数据格式</p>
    </div>

    <el-form label-width="100px">
      <el-form-item label="上传文件">
        <el-upload
          :auto-upload="false"
          :limit="1"
          accept=".xlsx,.xls"
          :on-change="handleFileChange"
          :on-remove="handleFileRemove"
          :file-list="fileList"
          drag
        >
          <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
          <div class="el-upload__text">
            拖拽文件到此处，或 <em>点击选择文件</em>
          </div>
          <template #tip>
            <div class="el-upload__tip">
              支持 .xlsx 和 .xls 格式文件
            </div>
          </template>
        </el-upload>
      </el-form-item>

      <el-form-item label="更新模式">
        <el-switch v-model="createMode" />
        <span class="conflict-sub-label">
          {{ createIfNotExists ? '无则创建' : '有则跳过' }}
        </span>
        <el-tooltip
          content="勾选: 不存在则创建 (upsert); 不勾选: 已存在则跳过, 仅导入新行 (skip)"
          placement="top">
          <el-icon class="conflict-help"><QuestionFilled /></el-icon>
        </el-tooltip>
      </el-form-item>

      <el-form-item label="模板下载">
        <el-button type="primary" link @click="downloadTemplate">
          <el-icon><Download /></el-icon>
          {{ multiTypeMode ? '下载全局导入模板' : `下载 ${objectTypeName} 导入模板` }}
        </el-button>
      </el-form-item>
    </el-form>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { UploadFilled, QuestionFilled, Download } from '@element-plus/icons-vue'

const props = defineProps({
  multiTypeMode: {
    type: Boolean,
    default: false
  },
  availableMultiTypes: {
    type: Array,
    default: () => []
  },
  selectedMultiTypes: {
    type: Array,
    default: () => []
  },
  objectTypeName: {
    type: String,
    default: ''
  },
  createIfNotExists: {
    type: Boolean,
    default: true
  },
  fileList: {
    type: Array,
    default: () => []
  },
  handleFileChange: {
    type: Function,
    required: true
  },
  handleFileRemove: {
    type: Function,
    required: true
  },
  downloadTemplate: {
    type: Function,
    required: true
  }
})

const emit = defineEmits(['update:selectedMultiTypes', 'update:createIfNotExists'])

// 复选框组 / 更新模式开关: 以父组件 ref 为唯一数据源
const selectedTypes = computed({
  get: () => props.selectedMultiTypes,
  set: (val) => emit('update:selectedMultiTypes', val)
})

const createMode = computed({
  get: () => props.createIfNotExists,
  set: (val) => emit('update:createIfNotExists', val)
})
</script>

<style scoped lang="scss">
.import-info {
  margin-bottom: var(--spacing-lg);

  p {
    margin: 0 0 var(--spacing-xs);
  }

  strong {
    color: var(--yonyou-orange-600, #ea580c);
  }
}

.tip {
  color: var(--el-text-color-secondary, #909399);
  font-size: var(--el-font-size-base, 14px);
}

.multi-type-section {
  margin-bottom: var(--spacing-lg);
  padding: var(--spacing-md);
  background: var(--el-fill-color-light, #f5f7fa);
  border-radius: var(--radius-md, 6px);

  &__label {
    margin-bottom: var(--spacing-sm);
    font-size: var(--el-font-size-small, 12px);
    font-weight: 500;
    color: var(--el-text-color-regular, #606266);
  }

  &__items {
    display: flex;
    flex-wrap: wrap;
    gap: var(--spacing-sm);
  }
}

.multi-type-checkbox {
  display: inline-flex;
  align-items: center;
  gap: var(--spacing-xs);
  padding: var(--spacing-xs) var(--spacing-sm);
  background: var(--el-bg-color, #fff);
  border-radius: var(--radius-sm, 4px);
  cursor: pointer;
  font-size: var(--el-font-size-base, 14px);

  input[type="checkbox"] {
    margin: 0;
  }
}

// [REMOVED v1.2.12 2026-06-17] .object-type-selector / .object-type-checkbox
// 死代码: 原用于"选择导入层级" UI, 该 UI 已删除

.el-upload__tip {
  margin-top: var(--spacing-xs);
  color: var(--el-text-color-secondary, #909399);
  font-size: var(--el-font-size-small, 12px);
}
</style>