<template>
  <el-dialog
    :model-value="visible && !isMinimized"
    :title="dialogTitle"
    width="680px"
    :close-on-click-modal="false"
    @update:model-value="handleDialogUpdate"
    @close="handleClose"
  >
    <div class="import-dialog-content">
      <el-steps :active="currentStep" finish-status="success" simple style="margin-bottom: 20px;">
        <el-step title="选择文件" />
        <el-step title="数据校验" />
        <el-step title="执行导入" />
        <el-step title="导入结果" />
      </el-steps>

      <ImportStepSelect
        v-if="currentStep === 0"
        v-model:selected-multi-types="selectedMultiTypes"
        v-model:create-if-not-exists="createIfNotExists"
        :multi-type-mode="multiTypeMode"
        :available-multi-types="availableMultiTypes"
        :object-type-name="objectTypeName"
        :file-list="fileList"
        :handle-file-change="handleFileChange"
        :handle-file-remove="handleFileRemove"
        :download-template="downloadTemplate"
      />

      <ImportStepPreview
        v-else-if="currentStep === 1"
        v-model:active-preview-sheets="activePreviewSheets"
        :previewing="previewing"
        :preview-progress="previewProgress"
        :progress-color="progressColor"
        :preview-result="previewResult"
        :has-validation-errors="hasValidationErrors"
        :total-preview-rows="totalPreviewRows"
        :error-count="errorCount"
        :preview-sheets-count="previewSheetsCount"
        :preview-warning-count="previewWarningCount"
        :preview-sheet-groups="previewSheetGroups"
        :copy-rows-to-clipboard="copyRowsToClipboard"
        :copy-headers="COPY_HEADERS"
      />

      <ImportStepProgress
        v-else-if="currentStep === 2"
        :import-progress="importProgress"
        :progress-color="progressColor"
        :current-type-name="currentTypeName"
        :current-index="currentIndex"
        :total-types="totalTypes"
      />

      <ImportStepResult
        v-else-if="currentStep === 3"
        v-model:active-import-sheets="activeImportSheets"
        :import-result="importResult"
        :has-any-failure="hasAnyFailure"
        :has-any-warning="hasAnyWarning"
        :total-success-count="totalSuccessCount"
        :total-created-count="totalCreatedCount"
        :total-updated-count="totalUpdatedCount"
        :total-deleted-count="totalDeletedCount"
        :total-skipped-count="totalSkippedCount"
        :total-failed-count="totalFailedCount"
        :total-warning-count="totalWarningCount"
        :has-cascade-failure="hasCascadeFailure"
        :cascade-root-type-name="cascadeRootTypeName"
        :import-results-table="importResultsTable"
        :get-type-successes="getTypeSuccesses"
        :get-type-errors="getTypeErrors"
        :get-type-warnings="getTypeWarnings"
        :get-type-skipped="getTypeSkipped"
        :copy-rows-to-clipboard="copyRowsToClipboard"
        :copy-headers="COPY_HEADERS"
        :operation-label="operationLabel"
        :operation-tag-type="operationTagType"
      />
    </div>

    <template #footer>
      <el-button v-if="currentStep > 0 && currentStep < 3" @click="prevStep">上一步</el-button>
      <el-button @click="handleClose">{{ currentStep === 3 ? '关闭' : '取消' }}</el-button>
      <!-- 最小化: 隐藏弹窗, 保留状态, 右下角浮动卡片可恢复 -->
      <el-button
        v-if="currentStep === 1 || currentStep === 2 || currentStep === 3"
        link
        type="primary"
        @click="minimizeDialog"
      >最小化</el-button>
      <el-button
        v-if="currentStep === 0"
        type="primary"
        :disabled="!selectedFile"
        @click="startPreview"
      >
        下一步：校验数据
      </el-button>
      <el-button
        v-if="currentStep === 1 && previewResult"
        type="primary"
        :disabled="!canImport"
        @click="startImport"
      >
        下一步：执行导入
      </el-button>
    </template>
  </el-dialog>

  <!-- 最小化浮动卡片: 右下角悬浮, 点击恢复弹窗 -->
  <Teleport to="body">
    <Transition name="mini-slide">
      <div
        v-if="isMinimized && visible"
        class="import-mini-float"
        @click="restoreDialog"
      >
        <div class="import-mini-float__icon">
          <el-icon :size="20"><UploadFilled /></el-icon>
        </div>
        <div class="import-mini-float__body">
          <div class="import-mini-float__title">{{ miniSummary.step }}</div>
          <div class="import-mini-float__detail">{{ miniSummary.detail }}</div>
        </div>
        <div class="import-mini-float__action">展开</div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
import { UploadFilled } from '@element-plus/icons-vue'
import { useImportWizard } from './useImportWizard'
import ImportStepSelect from './ImportStepSelect.vue'
import ImportStepPreview from './ImportStepPreview.vue'
import ImportStepProgress from './ImportStepProgress.vue'
import ImportStepResult from './ImportStepResult.vue'

const props = defineProps({
  visible: {
    type: Boolean,
    default: false
  },
  objectType: {
    type: String,
    required: true
  },
  objectTypes: {
    type: Array,
    default: () => []
  },
  objectTypeLabels: {
    type: Object,
    default: () => ({})
  },
  multiTypeMode: {
    type: Boolean,
    default: false
  },
  context: {
    type: Object,
    default: () => ({})
  },
  fields: {
    type: Array,
    default: () => []
  },
  importOptions: {
    type: Object,
    default: () => ({})
  }
})

const emit = defineEmits(['update:visible', 'success', 'close'])

const {
  currentStep,
  isMinimized,
  selectedFile,
  fileList,
  createIfNotExists,
  conflictStrategy,
  previewing,
  previewResult,
  previewProgress,
  importResult,
  importProgress,
  currentTypeName,
  currentIndex,
  totalTypes,
  activePreviewSheets,
  activeImportSheets,
  availableMultiTypes,
  selectedMultiTypes,
  objectTypeName,
  dialogTitle,
  totalPreviewRows,
  errorCount,
  hasValidationErrors,
  canImport,
  totalSuccessCount,
  totalCreatedCount,
  totalUpdatedCount,
  totalDeletedCount,
  totalFailedCount,
  totalWarningCount,
  totalSkippedCount,
  hasAnyFailure,
  hasAnyWarning,
  importResultsTable,
  previewSheetsCount,
  previewWarningCount,
  previewSheetGroups,
  hasCascadeFailure,
  cascadeRootTypeName,
  getTypeErrors,
  getTypeWarnings,
  getTypeSuccesses,
  getTypeSkipped,
  COPY_HEADERS,
  copyRowsToClipboard,
  operationLabel,
  operationTagType,
  progressColor,
  handleFileChange,
  handleFileRemove,
  prevStep,
  startPreview,
  startImport,
  downloadTemplate,
  handleDialogUpdate,
  minimizeDialog,
  restoreDialog,
  miniSummary,
  handleClose
} = useImportWizard(props, emit)
</script>

<style scoped lang="scss">
.import-dialog-content {
  padding: var(--spacing-md) 0;
}

.step-content {
  min-height: 200px;
}

// [NEW v1.2.12 2026-06-19] 步骤标题不换行 (dialog 宽度不够时强制换行)
:deep(.el-step__title) {
  white-space: nowrap;
  font-size: var(--el-font-size-base, 14px);
}

// [NEW v1.2.32 2026-06-25] 最小化浮动卡片
.import-mini-float {
  position: fixed;
  right: 24px;
  bottom: 24px;
  z-index: 3000;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 16px;
  min-width: 240px;
  background: var(--el-bg-color, #fff);
  border: 1px solid var(--el-border-color-light, #e4e7ed);
  border-radius: var(--radius-md, 6px);
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.12);
  cursor: pointer;
  transition: box-shadow 0.2s, transform 0.2s;
  user-select: none;

  &:hover {
    box-shadow: 0 6px 24px rgba(0, 0, 0, 0.18);
    transform: translateY(-2px);
  }

  &__icon {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 36px;
    height: 36px;
    border-radius: 50%;
    background: rgba(234, 88, 12, 0.1);
    color: var(--yonyou-orange-600, #ea580c);
    flex-shrink: 0;
  }

  &__body {
    flex: 1;
    min-width: 0;
  }

  &__title {
    font-size: 13px;
    font-weight: 600;
    color: var(--el-text-color-primary, #303133);
    line-height: 1.4;
  }

  &__detail {
    font-size: 12px;
    color: var(--el-text-color-secondary, #909399);
    line-height: 1.4;
    margin-top: 2px;
  }

  &__action {
    font-size: 12px;
    color: var(--yonyou-orange-600, #ea580c);
    font-weight: 500;
    flex-shrink: 0;
    padding-left: 8px;
    border-left: 1px solid var(--el-border-color-lighter, #ebeef5);
  }
}

// 浮动卡片入场/出场动画
.mini-slide-enter-active,
.mini-slide-leave-active {
  transition: all 0.3s ease;
}

.mini-slide-enter-from,
.mini-slide-leave-to {
  opacity: 0;
  transform: translateY(20px);
}
</style>