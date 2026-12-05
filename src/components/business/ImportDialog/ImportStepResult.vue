<template>
  <!-- 步骤 4 导入结果 统计与失败告警明细 -->
  <div class="step-content">
    <div v-if="importResult" class="import-result">
      <!-- 步骤 4 紧凑顶部摘要: alert 与 6 列统计条 一行展示 -->
      <div class="import-summary">
        <el-alert
          v-if="!hasAnyFailure && !hasAnyWarning"
          :title="`导入成功（${totalSuccessCount} 条）`"
          type="success"
          show-icon
          :closable="false"
          class="import-summary__alert"
        >
          <template #default>
            <span>创建 <strong>{{ totalCreatedCount }}</strong>、更新 <strong>{{ totalUpdatedCount }}</strong>、删除 <strong>{{ totalDeletedCount }}</strong></span>
          </template>
        </el-alert>

        <el-alert
          v-else-if="!hasAnyFailure && hasAnyWarning"
          :title="`导入完成（存在 ${totalWarningCount} 条告警）`"
          type="warning"
          show-icon
          :closable="false"
          class="import-summary__alert"
        />

        <el-alert
          v-else
          :title="`导入完成，但有 ${totalFailedCount} 条错误`"
          type="error"
          show-icon
          :closable="false"
          class="import-summary__alert"
        />

        <!-- 步骤 4 总览统计条 紧凑 inline 6 列 -->
        <div class="overview-strip overview-strip--inline overview-strip--compact overview-strip--result">
          <div class="overview-strip__item overview-strip__item--success">
            <span class="overview-strip__value overview-strip__value--success">{{ totalCreatedCount }}</span>
            <span class="overview-strip__label">创建</span>
          </div>
          <div class="overview-strip__item overview-strip__item--primary">
            <span class="overview-strip__value overview-strip__value--primary">{{ totalUpdatedCount }}</span>
            <span class="overview-strip__label">更新</span>
          </div>
          <div class="overview-strip__item overview-strip__item--info">
            <span class="overview-strip__value overview-strip__value--info">{{ totalDeletedCount }}</span>
            <span class="overview-strip__label">删除</span>
          </div>
          <div class="overview-strip__item" :class="totalSkippedCount > 0 ? 'overview-strip__item--warning' : ''">
            <span class="overview-strip__value" :class="totalSkippedCount > 0 ? 'overview-strip__value--warning' : ''">{{ totalSkippedCount }}</span>
            <span class="overview-strip__label">跳过</span>
          </div>
          <div class="overview-strip__item" :class="totalFailedCount > 0 ? 'overview-strip__item--danger' : ''">
            <span class="overview-strip__value" :class="totalFailedCount > 0 ? 'overview-strip__value--danger' : ''">{{ totalFailedCount }}</span>
            <span class="overview-strip__label">失败</span>
          </div>
          <div class="overview-strip__item" :class="totalWarningCount > 0 ? 'overview-strip__item--orange' : ''">
            <span class="overview-strip__value" :class="totalWarningCount > 0 ? 'overview-strip__value--orange' : ''">{{ totalWarningCount }}</span>
            <span class="overview-strip__label">告警</span>
          </div>
        </div>
      </div>

      <!-- 级联失败 banner 改为模糊描述, 不量化下游条数
           原因: 之前的描述 "下游对象类型全部失败 (共 N 条)" 会让用户以为所有 N 条都是因为
           主对象失败导致的, 但实际许多下游 (如 annotation) 失败与主对象无直接或间接关系
           (例: 备注信息失败是 VALIDATION_FAILED - 关联对象ID 不能为空, 与业务对象是否
           失败无关, 是独立的 validation 失败)
           改为: 仅提示存在级联失败 + 让用户检查主对象, 不暴露具体下游数字 -->
      <div v-if="hasCascadeFailure" class="cascade-failure-banner" data-testid="cascade-banner">
        <div class="cascade-failure-banner__title">
          <el-icon><Warning /></el-icon>
          <span>检测到存在级联失败</span>
        </div>
        <div class="cascade-failure-banner__detail">
          主对象类型 <strong>{{ cascadeRootTypeName }}</strong> 存在导入失败，
          可能影响依赖它的下游对象类型。请优先检查并修复主对象类型的失败原因。
        </div>
      </div>

      <!-- 步骤 4 Sheet 折叠面板 按对象类型分组 -->
      <div v-if="importResult.results && Object.keys(importResult.results).length > 0" class="import-sheets">
        <h4 class="sheets-info__title">按对象类型查看：</h4>
        <el-collapse v-model="activeSheets" class="sheet-collapse-list">
          <el-collapse-item
            v-for="row in importResultsTable"
            :key="row.typeId"
            :name="row.typeId"
            class="sheet-collapse"
          >
            <template #title>
              <div class="sheet-collapse__header">
                <span class="sheet-collapse__title">{{ row.type }}</span>
                <span class="sheet-collapse__tags">
                  <el-tag v-if="row.failed > 0" type="danger" size="small">{{ row.failed }} 失败</el-tag>
                  <el-tag v-if="row.warning > 0" type="warning" size="small">{{ row.warning }} 告警</el-tag>
                  <el-tag v-if="row.skipped > 0" type="info" size="small">{{ row.skipped }} 跳过</el-tag>
                </span>
              </div>
            </template>
            <div class="sheet-collapse__content">
              <el-tabs v-model="row.activeTab" class="sheet-tabs">
                <el-tab-pane :label="`成功 (${row.successCount})`" name="success">
                  <div v-if="getTypeSuccesses(row.typeId).length > 0" class="tab-toolbar">
                    <el-button link size="small" @click="copyRowsToClipboard(getTypeSuccesses(row.typeId), COPY_HEADERS.importSuccess)">
                      <el-icon><CopyDocument /></el-icon> 复制到剪贴板
                    </el-button>
                  </div>
                  <el-table
                    v-if="getTypeSuccesses(row.typeId).length > 0"
                    :data="getTypeSuccesses(row.typeId)"
                    size="small"
                    border
                    max-height="300"
                    row-key="row"
                  >
                    <el-table-column prop="row" label="行号" width="60" align="center" />
                    <el-table-column prop="operation" label="操作" width="70" align="center">
                      <template #default="{ row: okRow }">
                        <el-tag size="small" :type="operationTagType(okRow.operation)">{{ operationLabel(okRow.operation) }}</el-tag>
                      </template>
                    </el-table-column>
                    <el-table-column prop="code" label="业务编码" width="160" show-overflow-tooltip />
                    <el-table-column prop="name" label="名称" min-width="200" show-overflow-tooltip />
                  </el-table>
                  <p v-else class="tip">无成功记录</p>
                </el-tab-pane>
                <el-tab-pane :label="`失败 (${row.failed})`" name="errors">
                  <div v-if="getTypeErrors(row.typeId).length > 0" class="tab-toolbar">
                    <el-button link size="small" @click="copyRowsToClipboard(getTypeErrors(row.typeId), COPY_HEADERS.importError)">
                      <el-icon><CopyDocument /></el-icon> 复制到剪贴板
                    </el-button>
                  </div>
                  <el-table
                    v-if="getTypeErrors(row.typeId).length > 0"
                    :data="getTypeErrors(row.typeId)"
                    size="small"
                    border
                    max-height="300"
                    row-key="row"
                  >
                    <el-table-column type="expand" width="40">
                      <template #default="{ row: errRow }">
                        <div class="error-detail">
                          <div class="error-detail__section">
                            <div class="error-detail__label">完整错误信息：</div>
                            <div class="error-detail__message">{{ errRow.message }}</div>
                          </div>
                        </div>
                      </template>
                    </el-table-column>
                    <el-table-column prop="row" label="行号" width="60" align="center" />
                    <el-table-column prop="operation" label="操作" width="70" align="center">
                      <template #default="{ row: errRow }">
                        <el-tag size="small" :type="operationTagType(errRow.operation)">{{ operationLabel(errRow.operation) }}</el-tag>
                      </template>
                    </el-table-column>
                    <el-table-column prop="field" label="字段" width="100" />
                    <el-table-column prop="message" label="错误信息" min-width="220" show-overflow-tooltip>
                      <template #default="{ row: errRow }">
                        <span class="message-summary">{{ errRow.message }}</span>
                      </template>
                    </el-table-column>
                  </el-table>
                  <p v-else class="tip">无失败记录</p>
                </el-tab-pane>
                <el-tab-pane :label="`告警 (${row.warning})`" name="warnings">
                  <div v-if="getTypeWarnings(row.typeId).length > 0" class="tab-toolbar">
                    <el-button link size="small" @click="copyRowsToClipboard(getTypeWarnings(row.typeId), COPY_HEADERS.importWarning)">
                      <el-icon><CopyDocument /></el-icon> 复制到剪贴板
                    </el-button>
                  </div>
                  <el-table
                    v-if="getTypeWarnings(row.typeId).length > 0"
                    :data="getTypeWarnings(row.typeId)"
                    size="small"
                    border
                    max-height="300"
                    row-key="row"
                  >
                    <el-table-column prop="row" label="行号" width="60" align="center" />
                    <el-table-column prop="operation" label="操作" width="70" align="center">
                      <template #default="{ row: warnRow }">
                        <el-tag size="small" type="warning">{{ operationLabel(warnRow.operation) }}</el-tag>
                      </template>
                    </el-table-column>
                    <el-table-column prop="field" label="字段" width="100" />
                    <el-table-column prop="message" label="告警信息" min-width="220" show-overflow-tooltip>
                      <template #default="{ row: warnRow }">
                        <span class="message-summary">{{ warnRow.message }}</span>
                      </template>
                    </el-table-column>
                  </el-table>
                  <p v-else class="tip">无告警</p>
                </el-tab-pane>
                <el-tab-pane :label="`跳过 (${row.skipped})`" name="skipped">
                  <div v-if="getTypeSkipped(row.typeId).length > 0" class="tab-toolbar">
                    <el-button link size="small" @click="copyRowsToClipboard(getTypeSkipped(row.typeId), COPY_HEADERS.importSkipped)">
                      <el-icon><CopyDocument /></el-icon> 复制到剪贴板
                    </el-button>
                  </div>
                  <el-table
                    v-if="getTypeSkipped(row.typeId).length > 0"
                    :data="getTypeSkipped(row.typeId)"
                    size="small"
                    border
                    max-height="300"
                    row-key="row"
                  >
                    <el-table-column prop="row" label="行号" width="60" align="center" />
                    <el-table-column prop="operation" label="操作" width="70" align="center">
                      <template #default="{ row: skipRow }">
                        <el-tag size="small" type="info">{{ operationLabel(skipRow.operation) }}</el-tag>
                      </template>
                    </el-table-column>
                    <el-table-column prop="code" label="业务编码" width="160" show-overflow-tooltip />
                    <el-table-column prop="name" label="名称" min-width="200" show-overflow-tooltip />
                  </el-table>
                  <p v-else class="tip">无跳过记录</p>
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
import { Warning, CopyDocument } from '@element-plus/icons-vue'

// 统计/明细数据全部由父组件注入；回调同样来自 useImportWizard / useImportResults
const props = defineProps({
  importResult: { type: Object, default: null },
  hasAnyFailure: { type: Boolean, default: false },
  hasAnyWarning: { type: Boolean, default: false },
  totalSuccessCount: { type: Number, default: 0 },
  totalCreatedCount: { type: Number, default: 0 },
  totalUpdatedCount: { type: Number, default: 0 },
  totalDeletedCount: { type: Number, default: 0 },
  totalSkippedCount: { type: Number, default: 0 },
  totalFailedCount: { type: Number, default: 0 },
  totalWarningCount: { type: Number, default: 0 },
  hasCascadeFailure: { type: Boolean, default: false },
  cascadeRootTypeName: { type: String, default: '' },
  importResultsTable: { type: Array, default: () => [] },
  activeImportSheets: { type: Array, default: () => [] },
  getTypeSuccesses: { type: Function, required: true },
  getTypeErrors: { type: Function, required: true },
  getTypeWarnings: { type: Function, required: true },
  getTypeSkipped: { type: Function, required: true },
  copyRowsToClipboard: { type: Function, required: true },
  COPY_HEADERS: { type: Object, required: true },
  operationLabel: { type: Function, required: true },
  operationTagType: { type: Function, required: true }
})

const emit = defineEmits(['update:activeImportSheets'])

// el-collapse 展开项: 与父组件 activeImportSheets 双向同步
const activeSheets = computed({
  get: () => props.activeImportSheets,
  set: (val) => emit('update:activeImportSheets', val)
})
</script>

<style scoped lang="scss">
@import './_import-steps-shared.scss';

.import-result {
  padding: 0;
}

.import-result > .el-alert {
  margin-bottom: var(--spacing-lg);
}

// [NEW v1.2.14 2026-06-19] 紧凑顶部摘要: alert + 统计条 一行展示
// [v1.2.30 2026-06-25] 简约风: alert 去掉彩色背景, 改为白底 + 3px 左侧色条
.import-summary {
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

// [NEW v1.2.12 2026-06-19] 级联失败 banner
// [v1.2.30 2026-06-25] 简约风: 白底 + 3px 黄色左边条, 去掉黄色背景
.cascade-failure-banner {
  margin-bottom: var(--spacing-md);
  padding: var(--spacing-sm) var(--spacing-md);
  background: var(--el-fill-color-blank, #fff);
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-left: 3px solid var(--el-color-warning, #e6a23c);
  border-radius: var(--radius-sm, 4px);
  color: var(--el-text-color-primary, #303133);

  &__title {
    display: flex;
    align-items: center;
    gap: var(--spacing-xs);
    font-weight: 500;
    color: var(--el-color-warning, #b88230);
    margin-bottom: var(--spacing-xs);
    font-size: var(--el-font-size-base, 14px);
  }

  &__detail {
    font-size: var(--el-font-size-small, 13px);
    line-height: 1.5;
    color: var(--el-text-color-regular, #606266);
  }
}

// [NEW v1.2.3 2026-06-17] 错误信息展开详情
// [v1.2.30 2026-06-25] 简约风: 错误消息白底 + 3px 红色左边条
.error-detail {
  padding: var(--spacing-sm) var(--spacing-md);
  background: var(--el-fill-color-blank, #fff);
  border-radius: var(--radius-sm, 4px);
  font-size: var(--el-font-size-small, 13px);

  &__section {
    margin-bottom: var(--spacing-sm);

    &:last-child {
      margin-bottom: 0;
    }
  }

  &__label {
    margin-bottom: var(--spacing-xs);
    font-weight: 500;
    color: var(--el-text-color-regular, #606266);
  }

  &__message {
    padding: var(--spacing-xs) var(--spacing-sm);
    background: var(--el-fill-color-blank, #fff);
    border: 1px solid var(--el-border-color-lighter, #ebeef5);
    border-left: 3px solid var(--el-color-danger, #f56c6c);
    border-radius: var(--radius-sm, 4px);
    color: var(--el-text-color-primary, #303133);
    word-break: break-all;
    white-space: pre-wrap;
    line-height: 1.5;
  }

  &__value {
    padding: var(--spacing-xs) var(--spacing-sm);
    background: var(--el-bg-color, #fff);
    border: 1px solid var(--el-border-color-lighter, #ebeef5);
    border-radius: var(--radius-sm, 2px);
    color: var(--el-text-color-primary, #303133);
    word-break: break-all;
    font-family: var(--el-font-family-mono, monospace);
  }
}

.message-summary {
  cursor: pointer;
}

.tip {
  color: var(--el-text-color-secondary, #909399);
  font-size: var(--el-font-size-base, 14px);
}
</style>