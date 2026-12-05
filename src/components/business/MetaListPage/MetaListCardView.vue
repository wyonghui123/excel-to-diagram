<!--
  MetaListCardView - MetaListPage 移动端卡片视图
  [2026-12-05 前端分层] 从 MetaListPage.vue 模板 261-382 行拆出。
  父组件仍保留 `<slot name="table">`，本组件只作为其默认内容的分支之一。
  注意：cell-* 具名插槽由父组件透传进来，保证祖父级自定义渲染不丢失。
-->
<template>
  <div v-loading="loading" class="meta-card-list">
    <div v-if="data.length === 0" class="list-empty-state">
      <el-icon :size="32" class="list-empty-icon"><FolderOpened /></el-icon>
      <div class="list-empty-title">{{ emptyText }}</div>
      <div v-if="emptyHint" class="list-empty-hint">{{ emptyHint }}</div>
    </div>

    <article
      v-for="row in data"
      :key="row[rowKey || 'id']"
      class="meta-card"
      :class="{ 'is-selected': isCardSelected(row) }"
    >
      <header class="meta-card__head">
        <el-checkbox
          v-if="selectionConfig.enabled"
          class="meta-card__check"
          :model-value="isCardSelected(row)"
          @click.stop
          @change="(v) => toggleCardSelection(row, v)"
        />
        <!-- [FIX 2026-10-13] 详情入口收敛到标题，参照 Ant Design 数据展示
             规范：「By default, click on the title to navigate to the
             details」。原先整卡绑 row-click，用户点卡片空白处也会跳详情，
             误触成本高；且双击在触屏上不是可靠手势（可能与缩放冲突），
             故双击也一并移除。标题后加箭头明示可点。 -->
        <component
          :is="cardTitleOpensDetail ? 'button' : 'span'"
          class="meta-card__title"
          :class="{ 'meta-card__title--link': cardTitleOpensDetail }"
          :type="cardTitleOpensDetail ? 'button' : undefined"
          @click="cardTitleOpensDetail && handleBusinessKeyClick(row)"
        >
          <span class="meta-card__title-text">{{ cardPrimary(row) ?? '-' }}</span>
          <el-icon
            v-if="cardTitleOpensDetail"
            class="meta-card__title-arrow"
            :size="12"
          ><ArrowRight /></el-icon>
        </component>
        <el-dropdown
          v-if="!inlineEditConfig?.enabled && hasRowActions"
          trigger="click"
          :teleported="false"
          popper-class="row-action-popper"
          class="meta-card__menu"
          @click.stop
          @command="(key) => handleDropdownCommand(key, row)"
        >
          <el-button size="small" link class="row-action-trigger">
            <el-icon :size="16"><MoreFilled /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu class="row-action-menu">
              <el-dropdown-item
                v-for="action in getRowActions(row)"
                :key="action.key"
                :command="action.key"
                :disabled="action.disabled"
                :divided="action.divided"
              >
                <el-icon :size="14">
                  <component :is="getActionIcon(action)" />
                </el-icon>
                {{ action.label }}
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </header>

      <dl class="meta-card__body">
        <div
          v-for="col in cardColumns"
          :key="col.prop"
          class="meta-card__row"
          @dblclick.stop
        >
          <dt class="meta-card__label">{{ col.label }}</dt>
          <dd class="meta-card__value">
            <!-- [FIX 2026-10-13] 卡片值优先走 cell slot，与表格的
                 自定义渲染保持一致。这里刻意不加 v-if：Vue 的具名
                 插槽没有「未提供」的运行时判定，一旦用 slots 判断
                 是否提供并据此跳过，该列的标签行会整行消失，
                 变成只有标签没有值。靠 slot 的 fallback 兜底即可。 -->
            <slot
              :name="`cell-${col.prop}`"
              :row="row"
              :column="col"
              :value="getCellDisplayValue(row, col)"
            >
              <FkLinkField
                v-if="isFkColumn(col)"
                :value="getFkIdValue(row, col)"
                :display-value="getFkDisplayValue(row, col)"
                :target-object-type="getFkTargetObjectType(col)"
                :link-object-type="getFkLinkObjectType(col)"
                :link-id="getFkLinkId(row, col)"
                :detail-mode="getFkDetailMode(col)"
                :link-disabled="isEmbeddedOrDialogMode"
                @navigate="handleFkNavigate"
              />
              <el-tag
                v-else-if="isBadgeColumn(col)"
                :type="getBadgeTagType(row, col) || 'primary'"
                size="small"
                effect="light"
              >{{ getBadgeDisplayValue(row, col) }}</el-tag>
              <span
                v-else-if="col.format === 'datetime' || col.type === 'datetime'"
              >{{ formatDate(getCellDisplayValue(row, col)) }}</span>
              <code
                v-else-if="col.format === 'code' && getCellDisplayValue(row, col)"
                class="cell-code-text"
              >{{ getCellDisplayValue(row, col) }}</code>
              <span v-else>{{ getCellDisplayValue(row, col) ?? '-' }}</span>
            </slot>
          </dd>
        </div>
      </dl>
    </article>
  </div>
</template>

<script setup>
import { ArrowRight, FolderOpened, MoreFilled } from '@element-plus/icons-vue'
import { formatDate } from '@/composables/useMetaList'
import FkLinkField from '@/components/business/FkLinkField/FkLinkField.vue'

defineOptions({ name: 'MetaListCardView' })

defineProps({
  loading: Boolean,
  data: { type: Array, default: () => [] },
  emptyText: String,
  emptyHint: String,
  rowKey: String,
  selectionConfig: { type: Object, default: () => ({}) },
  isCardSelected: Function,
  toggleCardSelection: Function,
  cardTitleOpensDetail: Boolean,
  handleBusinessKeyClick: Function,
  inlineEditConfig: { type: Object, default: null },
  hasRowActions: Boolean,
  getRowActions: Function,
  handleDropdownCommand: Function,
  getActionIcon: Function,
  cardColumns: { type: Array, default: () => [] },
  cardPrimary: Function,
  getCellDisplayValue: Function,
  isFkColumn: Function,
  getFkIdValue: Function,
  getFkDisplayValue: Function,
  getFkTargetObjectType: Function,
  getFkLinkObjectType: Function,
  getFkLinkId: Function,
  getFkDetailMode: Function,
  isEmbeddedOrDialogMode: Boolean,
  handleFkNavigate: Function,
  isBadgeColumn: Function,
  getBadgeTagType: Function,
  getBadgeDisplayValue: Function,
})
</script>

<style scoped>
.meta-card-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  padding: var(--spacing-sm);
  display: flex;
  flex-direction: column;
  gap: var(--spacing-sm);
}

.meta-card {
  background: var(--color-bg-container);
  border: 1px solid var(--color-border-light, #ebeef5);
  border-radius: var(--border-radius-md);
  padding: var(--spacing-sm) var(--spacing-md);
}

.meta-card.is-selected {
  border-color: var(--color-primary, #409eff);
  background: var(--color-primary-light-9, #ecf5ff);
}

.meta-card__head {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
}

.meta-card__check {
  flex-shrink: 0;
}

.meta-card__title {
  flex: 1;
  min-width: 0;
  font-weight: 500;
  font-size: var(--font-size-md);
  color: var(--color-text-primary);
  /* 长名称换行显示而非裁切 */
  word-break: break-word;
  line-height: 1.4;
}

/* [FIX 2026-10-13] 标题作为唯一详情入口，必须一眼可辨。
   用 button 元素是为了天然具备键盘可达性与 focus 样式，
   故需重置 UA 默认的边框/背景/字体对齐。 */
.meta-card__title--link {
  display: flex;
  align-items: flex-start;
  gap: 4px;
  margin: 0;
  padding: 0;
  border: none;
  background: none;
  font: inherit;
  color: var(--color-primary, #409eff);
  text-align: left;
  cursor: pointer;
}

.meta-card__title-text {
  flex: 1;
  min-width: 0;
  word-break: break-word;
}

/* 箭头跟文字同色但更淡，暗示"可进入"而非独立控件 */
.meta-card__title-arrow {
  flex-shrink: 0;
  margin-top: 4px;
  opacity: 0.55;
}

.meta-card__title--link:hover .meta-card__title-arrow {
  opacity: 1;
}

.meta-card__title--link:focus-visible {
  outline: 2px solid var(--color-primary, #409eff);
  outline-offset: 2px;
  border-radius: 2px;
}

.meta-card__menu {
  flex-shrink: 0;
}

.meta-card__body {
  margin: var(--spacing-sm) 0 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.meta-card__row {
  display: flex;
  align-items: flex-start;
  gap: var(--spacing-sm);
}

.meta-card__label {
  flex-shrink: 0;
  width: 88px;
  font-size: var(--font-size-sm);
  color: var(--color-text-tertiary);
  line-height: 20px;
}

.meta-card__value {
  margin: 0;
  flex: 1;
  min-width: 0;
  font-size: var(--font-size-sm);
  color: var(--color-text-primary);
  line-height: 20px;
  /* 关键修复：表格模式下长内容会溢出并叠字，卡片里允许正常换行 */
  word-break: break-word;
  white-space: normal;
}

.row-action-trigger {
  padding: 4px !important;
  min-width: 28px !important;
  height: 28px !important;
}

.row-action-trigger:hover {
  background-color: var(--color-primary-bg) !important;
}

.row-action-menu {
  min-width: 120px;
}
.row-action-menu .el-dropdown-menu__item {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
  padding: var(--spacing-sm) var(--spacing-md);
}

.row-action-menu .el-icon {
  color: var(--color-text-secondary);
}

.row-action-menu .el-dropdown-menu__item:not(.is-disabled):hover .el-icon {
  color: var(--color-primary);
}

/* 行操作下拉弹层：使用 :deep() 因为 popper 是 teleport=false 后渲染在组件内 */
:deep(.row-action-popper) {
  z-index: var(--z-index-select) !important;
}
</style>