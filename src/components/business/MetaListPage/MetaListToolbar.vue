<!--
  MetaListToolbar - MetaListPage 工具栏（搜索 / 筛选 / 列设置 / 密度 / 视图切换 / 批量操作等）
  [2026-12-05 前端分层] 从 MetaListPage.vue 模板 12-247 行拆出，DOM 结构与 class 保持不变。
  注意：父组件仍保留 `<slot name="toolbar">`，本组件只作为其默认内容。
-->
<template>
  <div v-if="!hideToolbar" class="toolbar">
    <div class="toolbar-left">
      <div v-if="searchFields.length > 0 && !hideToolbar" class="search-field">
        <el-input
          v-model="keywordModel"
          :placeholder="searchPlaceholder"
          clearable
          size="default"
          prefix-icon="Search"
          style="width: 280px"
          @keydown.enter="onKeywordSearch"
          @clear="onKeywordSearch"
        />
      </div>
      <el-button
        v-if="!hideToolbar"
        v-for="action in getFilteredToolbarActions(primaryToolbarActions)"
        :key="action.key"
        :type="action.variant || 'primary'"
        size="small"
        @click="onToolbarAction(action)"
      >
        {{ action.label }}
      </el-button>

      <template v-if="isPageMode && !hideToolbar">
        <el-button v-if="searchFields.length > 0" size="small" @click="onKeywordSearch">搜索</el-button>
        <el-button v-if="searchFields.length > 0" size="small" @click="onResetFilters">重置</el-button>

        <el-dropdown
          v-if="getFilteredToolbarActions(secondaryToolbarActions).length > 0"
          trigger="click"
          @command="onToolbarAction"
        >
          <el-button type="default" size="small">
            更多
            <el-icon class="el-icon--right"><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item
                v-for="action in getFilteredToolbarActions(secondaryToolbarActions)"
                :key="action.key"
                :command="action"
              >
                {{ action.label }}
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </template>

      <template v-if="visibleBatchActions.length > 0 && totalSelectedCount > 0 && !hideToolbar">
        <el-divider direction="vertical" />
        <div class="selection-info-wrapper">
          <span class="selection-info">
            已选择 {{ totalSelectedCount }} 项
          </span>
          <el-button
            type="text"
            size="small"
            class="clear-selection-btn"
            @click="clearAllSelection"
          >
            清除选择
          </el-button>
        </div>
        <el-button
          v-for="action in visibleBatchActions"
          :key="action.key"
          :type="action.variant || 'default'"
          size="small"
          @click="onBatchAction(action)"
        >
          {{ action.label }}
        </el-button>
      </template>

      <AssociationNavigationMenu
        v-if="isPageMode && navigableAssociations.length > 0 && !hideToolbar && !hideAssociationNavigation"
        :associations="navigableAssociations"
        :selected-ids="selectedIds"
        :loading="loading"
        @navigate="onAssociationNavigate"
      />
    </div>
    <div v-if="isPageMode && !hideToolbar" class="toolbar-right">
      <!-- [M3 2026-11-16] 列设置：仅整页列表；embedded 与 dialog 不启用个性化 -->
      <el-popover
        v-if="isPreferencesEnabled"
        trigger="click"
        placement="bottom-end"
        :width="260"
        popper-class="column-settings-popper"
      >
        <template #reference>
          <el-button type="default" size="small">
            <el-icon><Setting /></el-icon>
            列设置
          </el-button>
        </template>
        <div class="column-settings">
          <div class="column-settings__header">
            <span>列显示与顺序</span>
            <el-button link type="primary" size="small" @click="resetColumnPreferences">恢复默认</el-button>
          </div>
          <div class="column-settings__list">
            <div
              v-for="(column, index) in orderedColumns"
              :key="column.prop"
              class="column-settings__item"
            >
              <el-checkbox
                :model-value="!isColumnHidden(column.prop)"
                :disabled="!isColumnHidden(column.prop) && preferredColumns.length <= 1"
                @update:model-value="(checked) => toggleColumnHidden(column.prop, checked)"
              >
                {{ column.label }}
              </el-checkbox>
              <span class="column-settings__order">
                <el-button link size="small" title="前移" :disabled="index === 0" @click="moveColumn(index, -1)">
                  <el-icon><ArrowUp /></el-icon>
                </el-button>
                <el-button link size="small" title="后移" :disabled="index === orderedColumns.length - 1" @click="moveColumn(index, 1)">
                  <el-icon><ArrowDown /></el-icon>
                </el-button>
              </span>
            </div>
          </div>
        </div>
      </el-popover>
      <!-- [N3c-2 2026-12-14] 角色视图：仅当元数据声明 variant_access 时出现（未声明 ⇒ 无此入口） -->
      <el-dropdown
        v-if="roleViews.length"
        trigger="click"
        placement="bottom-end"
        @command="onApplyRoleView"
      >
        <el-button type="default" size="small" data-test="role-view-trigger">
          <el-icon><View /></el-icon>
          角色视图
        </el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item
              v-for="view in roleViews"
              :key="view.name"
              :command="view.name"
              :class="{ 'is-active': view.name === currentViewName }"
              :data-test="`role-view-${view.name}`"
            >
              {{ view.name }}
            </el-dropdown-item>
            <el-dropdown-item v-if="currentViewName" command="" divided data-test="role-view-reset">
              恢复默认视图
            </el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <!-- [13.10 B3 2026-12-13] 命名视图：整存整取当前列设置 + 分页 + 筛选 + 排序 -->
      <el-popover
        v-if="isPreferencesEnabled"
        trigger="click"
        placement="bottom-end"
        :width="280"
        popper-class="list-view-presets-popper"
      >
        <template #reference>
          <el-button type="default" size="small" data-test="view-presets-trigger">
            <el-icon><Star /></el-icon>
            视图
          </el-button>
        </template>
        <div class="view-presets">
          <div class="view-presets__header">
            <span>命名视图</span>
            <span v-if="viewPresetNames.length" class="view-presets__count">{{ viewPresetNames.length }}</span>
          </div>
          <div class="view-presets__save">
            <el-input
              v-model="newViewPresetName"
              size="small"
              maxlength="40"
              placeholder="保存当前视图为…"
              @keyup.enter="confirmSaveViewPreset"
            />
            <el-button
              size="small"
              type="primary"
              :disabled="!newViewPresetName.trim()"
              @click="confirmSaveViewPreset"
            >
              保存
            </el-button>
          </div>
          <div v-if="!viewPresetNames.length" class="view-presets__empty">暂无已保存视图</div>
          <div v-else class="view-presets__list">
            <div v-for="name in viewPresetNames" :key="name" class="view-presets__item">
              <el-button
                link
                type="primary"
                size="small"
                class="view-presets__name"
                :title="`应用视图：${name}`"
                @click="confirmApplyViewPreset(name)"
              >
                {{ name }}
              </el-button>
              <el-button link type="danger" size="small" @click="confirmDeleteViewPreset(name)">
                删除
              </el-button>
            </div>
          </div>
        </div>
      </el-popover>
      <el-button
        v-if="inlineEditConfig?.enabled && !inlineEditMode && !isExternallyControlled"
        type="default"
        size="small"
        @click="enableInlineEdit(true)"
      >
        <el-icon><Edit /></el-icon>
        编辑
      </el-button>
      <el-button
        v-if="inlineEditConfig?.enabled && inlineEditMode && !isExternallyControlled"
        type="primary"
        size="small"
        @click="disableInlineEdit"
      >
        完成编辑
      </el-button>
      <el-button
        v-if="hiddenFilterFields.length > 0"
        type="default"
        size="small"
        :plain="!advancedFilterVisible"
        @click="advancedFilterModel = !advancedFilterModel"
      >
        {{ advancedFilterModel ? '收起筛选' : '更多筛选' }}
        <el-icon class="filter-toggle-icon" :class="{ rotated: advancedFilterModel }">
          <ArrowDown />
        </el-icon>
      </el-button>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ArrowDown, ArrowUp, Edit, Setting, Star, View } from '@element-plus/icons-vue'
import AssociationNavigationMenu from './AssociationNavigationMenu.vue'

defineOptions({ name: 'MetaListToolbar' })

const props = defineProps({
  hideToolbar: Boolean,
  isPageMode: Boolean,
  searchFields: Array,
  keyword: { type: String, default: '' },
  searchPlaceholder: String,
  primaryToolbarActions: Array,
  secondaryToolbarActions: Array,
  getFilteredToolbarActions: Function,
  onKeywordSearch: Function,
  onResetFilters: Function,
  onToolbarAction: Function,
  visibleBatchActions: Array,
  totalSelectedCount: Number,
  clearAllSelection: Function,
  onBatchAction: Function,
  navigableAssociations: Array,
  selectedIds: {},
  loading: Boolean,
  hideAssociationNavigation: Boolean,
  onAssociationNavigate: Function,
  isPreferencesEnabled: Boolean,
  orderedColumns: Array,
  isColumnHidden: Function,
  preferredColumns: Array,
  toggleColumnHidden: Function,
  moveColumn: Function,
  resetColumnPreferences: Function,
  inlineEditConfig: { type: Object, default: null },
  inlineEditMode: Boolean,
  isExternallyControlled: Boolean,
  enableInlineEdit: Function,
  disableInlineEdit: Function,
  hiddenFilterFields: Array,
  advancedFilterVisible: Boolean,
  viewPresetNames: { type: Array, default: () => [] },
  // [N3c-2 2026-12-14] 角色视图：来自 meta.variant_access 的变体索引；默认空 ⇒ 不渲染入口
  roleViews: { type: Array, default: () => [] },
  currentViewName: { type: String, default: '' },
})

const emit = defineEmits([
  'update:keyword',
  'update:advancedFilterVisible',
  'save-view-preset',
  'apply-view-preset',
  'delete-view-preset',
  'apply-role-view',
])

// [13.10 B3 2026-12-13] 命名视图的输入框只是本地草稿，保存后清空
const newViewPresetName = ref('')

function confirmSaveViewPreset() {
  const name = newViewPresetName.value.trim()
  if (!name) return
  emit('save-view-preset', name)
  newViewPresetName.value = ''
}

function confirmApplyViewPreset(name) {
  emit('apply-view-preset', name)
}

function confirmDeleteViewPreset(name) {
  emit('delete-view-preset', name)
}

// [N3c-2 2026-12-14] 角色视图切换：命令值为变体名，空字符串表示恢复默认视图
function onApplyRoleView(name) {
  emit('apply-role-view', name || null)
}

// 父组件持有 keyword / advancedFilterVisible 的 ref，子组件通过 v-model 回写，保证状态单一来源。
const keywordModel = computed({
  get: () => props.keyword,
  set: (v) => emit('update:keyword', v),
})
const advancedFilterModel = computed({
  get: () => props.advancedFilterVisible,
  set: (v) => emit('update:advancedFilterVisible', v),
})
</script>

<style scoped>
.toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: nowrap;
  gap: 12px;
  padding: var(--spacing-sm) var(--spacing-md);
  background: var(--color-bg-container);
  /* [FIX 2026-06-12] Root-cause fix #9: 去掉 border-bottom 让 toolbar 和 table
     完全无缝衔接（之前是 1px solid #ebeef5 让两者看起来像独立的卡片） */
  border-bottom: none;
  overflow-x: auto;
  min-height: 44px;
  position: relative; /* Lock positioning context (2026-06-09 regression fix) */
  flex-shrink: 0;
  /* [FIX 2026-06-20 T-2026-06-20-002-v2] Sticky toolbar (SAP Dynamic Page Layout) - 滚动时工具栏吸顶 */
  position: sticky;
  top: 0;
  z-index: 10;
}

.toolbar-left {
  display: flex;
  align-items: center;
  gap: 12px;
  flex: 1;
  min-width: 0;
  overflow-x: auto;

  .search-field {
    flex-shrink: 0;
  }

  .selection-info-wrapper {
    flex-shrink: 0;
  }
}

.toolbar-right {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}

/* ==========================================================================
   [2026-10-12 移动端适配] ≤768px
   注意：.meta-list-page 的 overflow:hidden 与 .toolbar 的 flex-wrap:nowrap
   是2026-06-09 为修PC 端工具栏漂移回归刻意保留的
   (docs/lessons-learned/layout/toolbar-drift-recurrence.md)，
   故本段只在窄屏断点内覆盖，不动 PC 行为。
   [FIX 2026-10-13] 本段原先写在 .toolbar 基础样式之前，同优先级下
   被后面的 nowrap / flex:1 / flex-shrink:0 全部覆盖，实测 wrap 仍为
   nowrap、按钮溢出屏幕。故移到基础样式之后定义。
   ========================================================================== */
@media screen and (max-width: 768px) {
  .toolbar {
    /* 窄屏允许换行，避免只能横滑发现隐藏按钮 */
    flex-wrap: wrap;
    height: auto;
  }

  /* 换行后两侧各占整行，按钮自然铺开。
     flex 必须用简写整体覆盖：基础样式里 .toolbar-left 是 flex:1、
     .toolbar-right 是 flex-shrink:0，只改单个子属性会被残留项
     拉成 0 宽或禁收缩，故此处统一用 flex 简写重置。 */
  .toolbar-left,
  .toolbar-right {
    flex: 1 1 100%;
    /* 容器内部也要换行：搜索框 280px + 4 个按钮 ≈ 565px，
       390px 屏放不下，nowrap 会挤成横滑 */
    flex-wrap: wrap;
    gap: 8px;
  }

  /* [窄屏按钮行多余滚动条 2026-10-18] 关掉按钮行的横向滚动。
     根因（实测 390x844 内嵌备注区）：上面已用 flex-wrap:wrap 让按钮换行，
     但基础样式 .toolbar / .toolbar-left 上的 overflow-x:auto 没有被覆盖
     （那段窄屏规则只改了 flex-wrap，漏了 overflow-x）⇒ 换行后浏览器仍判定
     内容溢出，划出一条没有任何可滚动内容的滚动条。 */
  .toolbar,
  .toolbar-left {
    overflow-x: hidden;
  }

  /* [窄屏搜索框被裁 2026-10-18] 让输入框吃掉整行宽度，不再被裁掉右边框。
     模板给 el-input 写了内联 style="width:280px"，而基础样式
     .search-field 又是 flex-shrink:0 —— 两者叠加使输入框既固定 280px
     又拒绝收缩；390px 屏的备注区容器实测仅约 340px。
     为什么需要 !important：内联样式优先级高于任何非 !important 的类选择器。 */
  .toolbar .search-field {
    flex: 1 1 100%;
    min-width: 0;
  }

  .toolbar .search-field :deep(.el-input) {
    width: 100% !important;
  }

  /* [窄屏按钮间距 2026-10-17] 去掉 Element Plus 相邻按钮的默认 margin-left。 */
  .toolbar-left :deep(.el-button + .el-button),
  .toolbar-right :deep(.el-button + .el-button) {
    margin-left: 0;
  }

  /* [窄屏工具条底部空档 2026-10-17] 空 toolbar-right 不再占一整行。
     :has() 不支持时规则整条失效，退回现状（仅多 12px，无功能影响）。 */
  .toolbar-right:not(:has(> *)) {
    display: none;
  }
}

.filter-toggle-icon {
  margin-left: 2px;
  transition: transform 0.25s ease;

  &.rotated {
    transform: rotate(180deg);
  }
}

.selection-info-wrapper {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
}

.selection-info {
  font-size: var(--font-size-sm);
  color: var(--color-text-secondary);
}

/* [M3 2026-11-16] 列设置 popover */
.column-settings__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--spacing-xs, 4px);
  font-size: 13px;
  color: var(--color-text-secondary, #606266);
}

.column-settings__list {
  max-height: 320px;
  overflow-y: auto;
}

.column-settings__item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 2px 0;
}

.column-settings__item .el-checkbox {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.column-settings__order {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
}

/* [13.10 B3 2026-12-13] 命名视图 popover */
.view-presets__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
  font-size: 13px;
  color: var(--color-text-secondary, #606266);
}

.view-presets__count {
  font-size: 12px;
  color: var(--color-text-placeholder, #a8abb2);
}

.view-presets__save {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}

.view-presets__empty {
  padding: 6px 0;
  font-size: 12px;
  color: var(--color-text-placeholder, #a8abb2);
}

.view-presets__list {
  max-height: 280px;
  overflow-y: auto;
}

.view-presets__item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 2px 0;
}

.view-presets__name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  justify-content: flex-start;
}
</style>