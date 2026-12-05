<template>
  <!-- 步骤 2: 预览确认 -->
  <div class="step-content">
    <div v-if="previewing" class="loading-container">
      <el-progress
        :percentage="previewProgress.percent"
        :stroke-width="8"
        :color="progressColor"
      />
      <p class="loading-text">{{ previewProgress.message }}</p>
    </div>

    <div v-else-if="previewResult" class="preview-result">
      <!-- 步骤 2 紧凑顶部摘要: 一行展示 alert 与统计条 -->
      <div class="preview-summary">
        <el-alert
          v-if="!hasValidationErrors"
          title="数据校验通过"
          type="success"
          show-icon
          :closable="false"
          class="preview-summary__alert"
        >
          <template #default>
            <span>共 <strong>{{ totalPreviewRows }}</strong> 条数据可以导入</span>
          </template>
        </el-alert>
        <el-alert
          v-else
          :title="`数据校验发现问题（${errorCount} 条）`"
          type="warning"
          show-icon
          :closable="false"
          class="preview-summary__alert"
        />

        <!-- 步骤 2 总览统计条 紧凑 inline -->
        <div class="overview-strip overview-strip--inline overview-strip--compact">
          <div class="overview-strip__item overview-strip__item--primary">
            <span class="overview-strip__value overview-strip__value--primary">{{ totalPreviewRows }}</span>
            <span class="overview-strip__label">总行数</span>
          </div>
          <div class="overview-strip__item" :class="previewSheetsCount > 0 ? 'overview-strip__item--info' : ''">
            <span class="overview-strip__value" :class="previewSheetsCount > 0 ? 'overview-strip__value--info' : ''">{{ previewSheetsCount }}</span>
            <span class="overview-strip__label">数据表数</span>
          </div>
          <div class="overview-strip__item" :class="errorCount > 0 ? 'overview-strip__item--danger' : ''">
            <span class="overview-strip__value" :class="errorCount > 0 ? 'overview-strip__value--danger' : ''">{{ errorCount }}</span>
            <span class="overview-strip__label">错误数</span>
          </div>
          <div class="overview-strip__item" :class="previewWarningCount > 0 ? 'overview-strip__item--warning' : ''">
            <span class="overview-strip__value" :class="previewWarningCount > 0 ? 'overview-strip__value--warning' : ''">{{ previewWarningCount }}</span>
            <span class="overview-strip__label">告警数</span>
          </div>
        </div>
      </div>

      <!-- 步骤 2 Sheet 折叠面板 按对象类型分组 -->
      <div v-if="previewResult.sheets && previewResult.sheets.length > 0" class="preview-sheets">
        <h4 class="sheets-info__title">按数据表查看问题：</h4>
        <el-collapse v-model="activeSheets" class="sheet-collapse-list">
          <el-collapse-item
            v-for="sheet in previewSheetGroups"
            :key="sheet.name"
            :name="sheet.name"
            class="sheet-collapse"
          >
            <template #title>
              <div class="sheet-collapse__header">
                <span class="sheet-collapse__title">{{ sheet.name }}</span>
                <span class="sheet-collapse__tags">
                  <el-tag v-if="sheet.errorCount > 0" type="danger" size="small">{{ sheet.errorCount }} 错</el-tag>
                  <el-tag v-if="sheet.warningCount > 0" type="warning" size="small">{{ sheet.warningCount }} 警</el-tag>
                  <el-tag size="small" type="info">{{ sheet.rowCount }} 行</el-tag>
                </span>
              </div>
            </template>
            <div class="sheet-collapse__content">
              <el-tabs v-model="sheet.activeTab" class="sheet-tabs">
                <el-tab-pane label="错误" name="errors">
                  <div v-if="sheet.errors.length > 0" class="tab-toolbar">
                    <el-button link size="small" @click="copyRowsToClipboard(sheet.errors, COPY_HEADERS.previewError)">
                      <el-icon><CopyDocument /></el-icon> 复制到剪贴板
                    </el-button>
                  </div>
                  <el-table
                    v-if="sheet.errors.length > 0"
                    :data="sheet.errors"
                    size="small"
                    border
                    max-height="300"
                  >
                    <el-table-column prop="row" label="行号" width="80" align="center" />
                    <el-table-column prop="field" label="字段" width="120" />
                    <el-table-column prop="value" label="值" width="120" show-overflow-tooltip />
                    <el-table-column prop="message" label="错误信息" min-width="200" show-overflow-tooltip />
                  </el-table>
                  <p v-else class="tip">无错误</p>
                </el-tab-pane>
                <el-tab-pane label="告警" name="warnings">
                  <div v-if="sheet.warnings.length > 0" class="tab-toolbar">
                    <el-button link size="small" @click="copyRowsToClipboard(sheet.warnings, COPY_HEADERS.previewWarning)">
                      <el-icon><CopyDocument /></el-icon> 复制到剪贴板
                    </el-button>
                  </div>
                  <el-table
                    v-if="sheet.warnings.length > 0"
                    :data="sheet.warnings"
                    size="small"
                    border
                    max-height="300"
                  >
                    <el-table-column prop="row" label="行号" width="80" align="center" />
                    <el-table-column prop="field" label="字段" width="120" />
                    <el-table-column prop="value" label="值" width="120" show-overflow-tooltip />
                    <el-table-column prop="message" label="告警信息" min-width="200" show-overflow-tooltip />
                  </el-table>
                  <p v-else class="tip">无告警</p>
                </el-tab-pane>
              </el-tabs>
            </div>
          </el-collapse-item>
        </el-collapse>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { CopyDocument } from '@element-plus/icons-vue'

const props = defineProps({
  previewing: {
    type: Boolean,
    default: false
  },
  previewProgress: {
    type: Object,
    default: () => ({ percent: 0, message: '' })
  },
  progressColor: {
    type: [String, Function],
    default: ''
  },
  previewResult: {
    type: Object,
    default: null
  },
  hasValidationErrors: {
    type: Boolean,
    default: false
  },
  totalPreviewRows: {
    type: Number,
    default: 0
  },
  errorCount: {
    type: Number,
    default: 0
  },
  previewSheetsCount: {
    type: Number,
    default: 0
  },
  previewWarningCount: {
    type: Number,
    default: 0
  },
  previewSheetGroups: {
    type: Array,
    default: () => []
  },
  activePreviewSheets: {
    type: Array,
    default: () => []
  },
  copyRowsToClipboard: {
    type: Function,
    required: true
  },
  COPY_HEADERS: {
    type: Object,
    required: true
  }
})

const emit = defineEmits(['update:activePreviewSheets'])

// el-collapse 展开项: 与父组件 activePreviewSheets 双向同步
const activeSheets = computed({
  get: () => props.activePreviewSheets,
  set: (val) => emit('update:activePreviewSheets', val)
})
</script>

<style scoped lang="scss">
@import './_import-steps-shared.scss';

.loading-container {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--spacing-md);
  padding: var(--spacing-xl) 0;
}

.loading-text {
  color: var(--el-text-color-secondary, #909399);
  font-size: var(--el-font-size-base, 14px);
}

.preview-result {
  padding: 0;
}

.preview-result > .el-alert {
  margin-bottom: var(--spacing-lg);
}

// [NEW v1.2.14 2026-06-19] 紧凑顶部摘要: alert + 统计条 一行展示
// [v1.2.30 2026-06-25] 简约风: alert 去掉彩色背景, 改为白底 + 3px 左侧色条
.preview-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--spacing-md);
  margin-bottom: var(--spacing-md);
  padding: 0;

  &__alert {
    flex: 1 1 auto;
    min-width: 240px;
    margin-bottom: 0 !important;
    padding: 0;

    :deep(.el-alert) {
      background-color: var(--el-fill-color-blank, #fff) !important;
      border: 1px solid var(--el-border-color-lighter, #ebeef5) !important;
      border-left-width: 3px !important;
      border-radius: var(--radius-sm, 4px) !important;
      padding: 8px 12px !important;
    }

    :deep(.el-alert--success) {
      border-left-color: var(--el-color-success, #67c23a) !important;
    }

    :deep(.el-alert--warning) {
      border-left-color: var(--el-color-warning, #e6a23c) !important;
    }

    :deep(.el-alert--error) {
      border-left-color: var(--el-color-danger, #f56c6c) !important;
    }

    :deep(.el-alert__title) {
      font-size: var(--el-font-size-base, 14px) !important;
      font-weight: 500 !important;
    }
  }
}

.tip {
  color: var(--el-text-color-secondary, #909399);
  font-size: var(--el-font-size-base, 14px);
}
</style>