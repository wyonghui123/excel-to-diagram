<template>
  <div class="meta-list-page" :class="{ 'meta-list-page--compact': displayMode !== 'page' }">
    <NavigationSourceInfo
      v-if="isNavTarget && navSourceInfo"
      :source-type="navSourceInfo.sourceType"
      :source-ids="navSourceInfo.sourceIds"
      :source-names="navSourceInfo.sourceNames"
      :association-name="navSourceInfo.associationName"
      :association-label="navSourceInfo.associationLabel"
      @navigate-back="onNavigateBack"
    />
    <slot name="toolbar">
      <div v-if="!hideToolbar" class="toolbar">
        <div class="toolbar-left">
          <div v-if="searchFields.length > 0 && !hideToolbar" class="search-field">
            <el-input
              v-model="keyword"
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
          <!-- Inline Edit 模式切换按钮 -->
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
            @click="advancedFilterVisible = !advancedFilterVisible"
          >
            {{ advancedFilterVisible ? '收起筛选' : '更多筛选' }}
            <el-icon class="filter-toggle-icon" :class="{ rotated: advancedFilterVisible }">
              <ArrowDown />
            </el-icon>
          </el-button>
        </div>
      </div>

      <transition name="slide-expand">
        <div v-if="advancedFilterVisible && hiddenFilterFields.length > 0 && !hideToolbar" class="advanced-filter-panel">
          <el-form :model="filterValues" label-width="auto" size="small" inline>
            <el-form-item
              v-for="field in hiddenFilterFields"
              :key="field.key"
              :label="field.label"
            >
              <el-select
                v-if="field.type === 'select'"
                v-model="filterValues[field.key]"
                :placeholder="field.placeholder || `请选择${field.label}`"
                clearable
                :multiple="field.multiple"
                style="width: 180px"
                @change="handleFilterChange(field.key, $event)"
              >
                <el-option
                  v-for="opt in field.options || []"
                  :key="opt.value ?? opt"
                  :label="opt.label ?? opt"
                  :value="opt.value ?? opt"
                />
              </el-select>
              <el-date-picker
                v-else-if="isDateRangeType(field.type)"
                v-model="filterValues[field.key]"
                :type="field.type === 'datetime-range' || field.type === 'datetimerange' ? 'datetimerange' : 'daterange'"
                range-separator="-"
                start-placeholder="开始"
                end-placeholder="结束"
                style="width: 260px"
                :value-format="field.format || (field.type === 'datetime-range' || field.type === 'datetimerange' ? 'YYYY-MM-DD HH:mm:ss' : 'YYYY-MM-DD')"
                @change="handleFilterChange(field.key, $event)"
              />
              <div v-else-if="isNumberRangeType(field.type)" class="number-range-filter" style="width: 260px; display: flex; align-items: center; gap: 4px;">
                <el-input-number
                  v-model="filterValues[field.key + '_min']"
                  :placeholder="'最小'"
                  controls-position="right"
                  size="small"
                  style="width: 110px"
                />
                <span style="color: #909399; font-size: 12px;">至</span>
                <el-input-number
                  v-model="filterValues[field.key + '_max']"
                  :placeholder="'最大'"
                  controls-position="right"
                  size="small"
                  style="width: 110px"
                />
              </div>
              <el-input
                v-else
                v-model="filterValues[field.key]"
                :placeholder="field.placeholder || `请输入${field.label}`"
                clearable
                style="width: 180px"
                @keydown.enter="handleFilterChange(field.key, $event)"
                @clear="handleFilterChange(field.key, $event)"
              />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" size="small" @click="onKeywordSearch">查询</el-button>
              <el-button size="small" @click="resetAdvancedFilters">清空</el-button>
            </el-form-item>
          </el-form>
        </div>
      </transition>
    </slot>

    <slot name="table">
      <div class="table-section">
        <!-- [2026-10-13 移动端] 窄屏改渲染卡片，见 cardColumns 处的说明。
             与 el-table 互斥：卡片模式不含排序表头，故窄屏失去列排序能力
             （排序入口仍在表头筛选与工具栏中）。

             [FIX 2026-10-13 复用方回归] 此处曾用 v-if="isMobile"，导致
             embedded / dialog 类复用方在窄屏下也被卡片化 —— 但卡片内容
             由 useCardView（内含 displayMode==='page' 约束）驱动的
             cardColumns / cardPrimary 决定，embedded 下二者返回 []，
             于是渲染出「只有标题的 -、没有任何标签行」的空卡片列表，
             而依赖的 el-table 被 v-else 顶掉。审计日志页（embedded）
             实测中招。必须用 useCardView，与 v-else 严格互斥。 -->
        <div v-if="useCardView" v-loading="loading" class="meta-card-list">
          <div v-if="data.length === 0" class="list-empty-state">
            <el-icon :size="32" class="list-empty-icon"><FolderOpened /></el-icon>
            <div class="list-empty-title">{{ props.emptyText }}</div>
            <div v-if="props.emptyHint" class="list-empty-hint">{{ props.emptyHint }}</div>
          </div>

          <article
            v-for="row in data"
            :key="row[props.rowKey || 'id']"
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

        <div v-else class="table-wrapper">
          <el-table
            ref="tableRef"
            :key="tableKey"
            v-loading="loading"
            :data="data"
            :row-key="rowKey"
            :row-class-name="props.options.rowClassName || undefined"
            :default-sort="defaultSort"
            :sort="sortInfo"
            border
            class="custom-table"
            table-layout="fixed"
            :height="tableHeight"
            :max-height="tableMaxHeight"
            @sort-change="handleSortChange"
            @header-dragend="onHeaderDragEnd"
            @selection-change="onTableSelectionChange"
            @row-click="handleRowClick"
            @row-dblclick="handleRowDblClick"
          >
            <el-table-column
              v-if="selectionConfig.enabled"
              type="selection"
              width="55"
              fixed="left"
            />

            <el-table-column
              v-for="column in tableColumns"
              :key="column.prop"
              :prop="column.prop"
              :label="column.label"
              :width="getColumnWidth(column)"
              :min-width="column.minWidth"
              :sortable="column.sortable ? 'custom' : false"
              :fixed="column.fixed"
              :align="column.align || 'left'"
              :header-align="column.align || 'left'"
              :show-overflow-tooltip="column.showOverflowTooltip"
              :resizable="column.resizable !== false"
            >
              <template #header>
                <div class="column-header" :class="{ 'is-immutable': column.immutable && inlineEditMode, 'is-sortable': column.sortable }">
                  <el-tooltip
                    :content="column.label + (column.immutable && inlineEditMode ? ' (不可编辑)' : '')"
                    placement="top"
                    :show-after="300"
                    effect="dark"
                    :teleported="false"
                    popper-class="app-tooltip-popper"
                  >
                    <span
                      class="column-title"
                      :class="{ 'is-sortable': column.sortable }"
                      :title="column.sortable ? '点击列名排序' : ''"
                      @click.stop="onHeaderTitleClick(column)"
                    >
                      {{ column.label }}
                      <el-icon v-if="column.immutable && inlineEditMode" class="immutable-icon">
                        <Lock />
                      </el-icon>
                    </span>
                  </el-tooltip>
                  <!-- [FIX 2026-06-10] 自定义列头补回排序指示器：Element Plus 自定义 header
     插槽后内置 sort icon 丢失 -->
                  <span
                    v-if="column.sortable"
                    class="sort-indicator"
                    :class="getSortIndicatorClass(column)"
                    :title="getSortIndicatorTitle(column)"
                    @click.stop="onSortIndicatorClick(column)"
                  >
                    <el-icon class="sort-icon sort-icon--asc">
                      <CaretTop />
                    </el-icon>
                    <el-icon class="sort-icon sort-icon--desc">
                      <CaretBottom />
                    </el-icon>
                  </span>
                  <TableHeaderFilter
                    v-if="column.filterable"
                    :filter-type="column.filter_type || 'search'"
                    :options="column.filter_options || column.options || []"
                    :enum-type="column.enum_type || ''"
                    :placeholder="column.filter_placeholder || '输入搜索'"
                    :model-value="headerFilterValues[column.prop]"
                    :width="getFilterWidth(column)"
                    :value-help-config="column.valueHelpConfig || column.value_help || null"
                    :form-values="mergedFormValues"
                    @update:model-value="(val) => handleHeaderFilter(column.prop, val)"
                  />
                </div>
              </template>

              <template #default="{ row }">
                <InlineEditCell
                  v-if="inlineEditMode"
                  :row="row"
                  :field-name="column.prop"
                  :field-config="getFieldEditConfig(column.prop)"
                  :value="getCellValue(row, column.prop)"
                  :editing="isCellEditable(row, column.prop) && isEditing(row.id, column.prop)"
                  :hovered="isHovered(row.id, column.prop)"
                  :mode="isExternallyControlled ? 'direct' : (inlineEditConfig?.mode || 'quick')"
                  :original-value="row[column.prop]"
                  :editable="isCellEditable(row, column.prop)"
                  :immutable="column.immutable"
                  @hover="setHoveredCell(row.id, column.prop)"
                  @leave="clearHoveredCell()"
                  @start-edit="startEditCell(row, column.prop)"
                  @finish-edit="finishEditCell(true)"
                  @cancel-edit="finishEditCell(false)"
                  @update:value="(val) => updateDraftValue(row.id, column.prop, val)"
                />
                
                <template v-if="!inlineEditMode">
                <FkLinkField
                  v-if="isFkColumn(column)"
                  :value="getFkIdValue(row, column)"
                  :display-value="getFkDisplayValue(row, column)"
                  :target-object-type="getFkTargetObjectType(column)"
                  :link-object-type="getFkLinkObjectType(column)"
                  :link-id="getFkLinkId(row, column)"
                  :detail-mode="getFkDetailMode(column)"
                  :link-disabled="isEmbeddedOrDialogMode"
                  @navigate="handleFkNavigate"
                />
                <span
                  v-else-if="column.link && row[column.prop]"
                  class="bk-link"
                  @click.stop="handleColumnLinkClick(row, column)"
                >
                  {{ row[column.prop] }}
                </span>
                <span v-else-if="column.link && !row[column.prop]" class="bk-empty">-</span>
                <span
                  v-else-if="isBusinessKeyColumn(column) && row[column.prop]"
                  class="bk-link bk-link--primary"
                  title="查看本对象详情"
                  @click.stop="handleBusinessKeyClick(row)"
                >
                  {{ row[column.prop] }}
                </span>
                <span v-else-if="isBusinessKeyColumn(column)" class="bk-empty">-</span>
                
                <template v-else-if="isBadgeColumn(column)">
                  <el-tag
                    :type="getBadgeTagType(row, column) || 'primary'"
                    size="small"
                    effect="light"
                  >
                    {{ getBadgeDisplayValue(row, column) }}
                  </el-tag>
                </template>
                
                <slot v-else-if="$slots[`cell-${column.prop}`]" :name="`cell-${column.prop}`" :row="row" :column="column">
                  {{ row[column.prop] ?? '-' }}
                </slot>
                
                <template v-else>
                  <template v-if="column.format === 'datetime' || column.type === 'datetime'">
                    {{ formatDate(getCellDisplayValue(row, column)) }}
                  </template>
                  <template v-else-if="column.format === 'code' && getCellDisplayValue(row, column)">
                    <code class="cell-code-text">{{ getCellDisplayValue(row, column) }}</code>
                  </template>
                  <template v-else-if="column.type === 'ellipsis'">
                    <span class="ellipsis-text">{{ getCellDisplayValue(row, column) || '-' }}</span>
                  </template>
                  <template v-else>
                    {{ getCellDisplayValue(row, column) ?? '-' }}
                  </template>
                </template>
                </template>
              </template>
            </el-table-column>

            <!-- 操作列：仅在有行级操作且非inline编辑时显示 -->
            <el-table-column
              v-if="!inlineEditConfig?.enabled && hasRowActions"
              label=""
              :width="50"
              fixed="right"
              header-align="center"
              align="center"
              class-name="action-column"
            >
              <template #default="{ row }">
                <el-dropdown
                  v-if="getRowActions(row).length > 0"
                  trigger="click"
                  :teleported="true"
                  popper-class="row-action-popper"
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
              </template>
            </el-table-column>

            <!-- [2026-10-20] 兜底详情入口列：对象无业务键列时渲染（party_relation 等薄关系
                 对象全部列 business_key=false ⇒ 表格里没有任何可点进详情的列），否则不渲染、
                 对有业务键列的对象零影响。复用 bk-link 样式与 handleBusinessKeyClick 既有分派。 -->
            <el-table-column
              v-if="showDetailEntryColumn"
              label=""
              :width="70"
              fixed="right"
              header-align="center"
              align="center"
              class-name="detail-entry-column"
            >
              <template #default="{ row }">
                <span
                  class="bk-link bk-link--primary"
                  title="查看本对象详情"
                  @click.stop="handleBusinessKeyClick(row)"
                >详情</span>
              </template>
            </el-table-column>

            <!-- [MOMP 2026-08-30] 自定义空态：未选择范围时给出明确指示，替代默认"暂无数据" -->
            <template #empty>
              <div class="list-empty-state">
                <el-icon :size="32" class="list-empty-icon"><FolderOpened /></el-icon>
                <div class="list-empty-title">{{ props.emptyText }}</div>
                <div v-if="props.emptyHint" class="list-empty-hint">{{ props.emptyHint }}</div>
              </div>
            </template>
          </el-table>
        </div>
      </div>
    </slot>

    <!-- Inline Edit 工具栏 -->
    <InlineEditToolbar
      v-if="inlineEditConfig?.enabled && !isExternallyControlled"
      :show="hasUnsavedChanges"
      :draft-count="draftValues.size"
      :position="inlineEditConfig?.toolbarPosition || 'bottom'"
      :saving="loading"
      @save="saveDraftValues"
      @cancel="cancelInlineEdit"
    />

    <slot name="pagination">
      <div v-if="showPagination" class="pagination-wrapper">
        <el-pagination
          v-model:current-page="pagination.current"
          v-model:page-size="pagination.pageSize"
          :page-sizes="paginationConfig.pageSizes"
          :total="pagination.total"
          :layout="effectivePaginationLayout"
          :pager-count="effectivePagerCount"
          :background="paginationConfig.background"
          @size-change="handlePageSizeChange"
          @current-change="handlePageChange"
        />
      </div>
    </slot>

    <slot name="dialogs">
    </slot>

    <ExportDialog
      v-model:visible="showExportDialog"
      :object-type="objectType"
      :object-type-name="metaConfig?.name || ''"
      :current-count="data.length"
      :total-count="filteredTotalCount"
      :filters="exportFilters"
      :sort-info="sortInfo"
      :default-sort="defaultSort"
      @success="handleExportSuccess"
      @close="showExportDialog = false"
    />

    <ImportDialog
      v-model:visible="showImportDialog"
      :object-type="objectType"
      :fields="visibleColumns"
      :import-options="importOptions"
      :context="importContext"
      @success="handleImportSuccess"
      @close="showImportDialog = false"
    />

    <DetailPage
      v-if="enableDetailPage && showDetailDrawer && (detailCreateMode || selectedDetailId)"
      v-model="showDetailDrawer"
      v-model:id="selectedDetailId"
      :object-type="objectType"
      :title="detailTitle"
      :edit-mode="detailEditMode"
      :create-mode="detailCreateMode"
      :initial-data="detailCreateMode ? createInitialValues : {}"
      :show-delete="enableAutoDelete"
      @delete="handleDetailDelete"
      @close="handleDetailClose"
      @created="handleDetailCreated"
      @saved="handleDetailSaved"
    />

    <ConfirmDialog
      v-if="enableAutoDelete"
      v-model="showDeleteConfirm"
      :title="deleteConfirmTitle"
      :message="deleteConfirmMessage"
      :loading="deleteLoading"
      @confirm="executeDelete"
    />
  </div>
</template>

<script setup>
import { ArrowDown, ArrowUp, ArrowRight, Edit, Setting, Lock, MoreFilled, CaretTop, CaretBottom, FolderOpened } from '@element-plus/icons-vue'
import { formatDate } from '@/composables/useMetaList'
import { useListActionStore } from '@/stores/listActionStore'
import TableHeaderFilter from '@/components/business/TableHeaderFilter/TableHeaderFilter.vue'
import ExportDialog from '@/components/business/ExportDialog/ExportDialog.vue'
import ImportDialog from '@/components/business/ImportDialog/ImportDialog.vue'
import { DetailPage } from '@/components/business/DetailPage'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import InlineEditCell from './InlineEditCell.vue'
import InlineEditToolbar from './InlineEditToolbar.vue'
import AssociationNavigationMenu from './AssociationNavigationMenu.vue'
import NavigationSourceInfo from './NavigationSourceInfo.vue'
import FkLinkField from '@/components/business/FkLinkField/FkLinkField.vue'
import { useMetaListPage } from './useMetaListPage'

// [FR-004] 声明组件名以支持 keep-alive include 白名单匹配
defineOptions({ name: 'MetaListPage' })

const props = defineProps({
  objectType: {
    type: String,
    required: true
  },
  // [M0 2026-11-16] YAML variants 视图名；空 = 基础视图（行为不变）
  viewName: {
    type: String,
    default: ''
  },
  options: {
    type: Object,
    default: () => ({})
  },
  initialFilters: {
    type: Object,
    default: () => ({})
  },
  importOptions: {
    type: Object,
    default: () => ({ validateBeforeImport: true })
  },
  rowActionsWidth: {
    type: [Number, String],
    default: 200
  },
  enableDetail: {
    type: Boolean,
    default: true
  },
  enableAutoCrud: {
    type: Boolean,
    default: true
  },
  rowMutability: {
    type: String,
    default: null,
    validator: (v) => [null, 'locked', 'extensible', 'fullEditable'].includes(v)
  },
  externalEditing: {
    type: Boolean,
    default: null
  },
  // [MOMP 2026-08-30] 空态文案（用于"未选择范围"等场景给出明确指示，替代默认"暂无数据"）
  emptyText: {
    type: String,
    default: '暂无数据'
  },
  emptyHint: {
    type: String,
    default: ''
  },
  // ========== compact mode props ==========
  displayMode: {
    type: String,
    default: 'page',
    validator: (v) => ['page', 'embedded', 'dialog'].includes(v)
  },
  hideToolbar: {
    type: Boolean,
    default: false
  },
  columnsOverride: {
    type: Array,
    default: null
  },
  // [FIX 2026-06-14] 排除的列 key 列表（page 模式生效，传入后从 meta columns 过滤掉指定 key）
  // 适用场景: 子对象页的 children 列表 (如 product → version) 隐藏冗余的父对象列
  excludeColumnKeys: {
    type: Array,
    default: () => []
  },
  excludeIds: {
    type: Array,
    default: () => []
  },
  rowKey: {
    type: String,
    default: 'id'
  },
  rowActionsOverride: {
    type: Array,
    default: null
  },
  extraRowActions: {
    type: Array,
    default: null
  },
  toolbarActionsOverride: {
    type: Array,
    default: null
  },
  batchActionsOverride: {
    type: Array,
    default: null
  },
  extraBatchActions: {
    type: Array,
    default: () => []
  },
  hideAssociationNavigation: {
    type: Boolean,
    default: true
  }
})

const emit = defineEmits([
  'action',
  'create',
  'edit',
  'delete',
  'detail',
  'export',
  'import',
  'batch-delete',
  'batch-action',
  'data-loaded',
  'request-edit',
  'toolbar-action',
  'selection-change',
  'row-click',
  'row-dblclick'
])

const {
  metaConfig,
  columns,
  visibleColumns,
  data,
  loading,
  selectedRows,
  selectedIds,
  totalSelectedCount,
  filterFields,
  visibleFilterFields,
  filterValues,
  headerFilterValues,
  contextFilters,
  setContextFilters,
  searchFields,
  keyword,
  toolbarActions,
  rowActions,
  batchActions,
  pagination,
  paginationConfig,
  sortInfo,
  defaultSort,
  filteredTotalCount,
  selectionConfig,
  exportFilters,
  init,
  loadList,
  refresh,
  handleAction,
  handleToolbarAction,
  handleBatchAction,
  handleSortChange,
  handlePageChange,
  handlePageSizeChange,
  handleSelectionChange,
  handleHeaderFilter,
  resetFilters,
  handleFilter,
  getRowActions,
  clearAllSelection,
  showExportDialog,
  showImportDialog,
  handleExportSuccess,
  handleImportSuccess,
  handleBatchExport,
  handleBatchImport,
  inlineEditConfig,
  inlineEditMode,
  draftValues,
  editingCell,
  hoveredCell,
  hasUnsavedChanges,
  enableInlineEdit,
  disableInlineEdit,
  startEditCell,
  finishEditCell,
  updateDraftValue,
  addNewRow,
  removeNewRow,
  cancelInlineEdit,
  saveDraftValues,
  getDraftCreates,
  isCellEditable,
  getFieldEditConfig,
  getCellValue,
  isEditing,
  isHovered,
  setHoveredCell,
  clearHoveredCell,
  navigableAssociations,
  getNavigableAssociations,
  batchGetAssociationCounts,
  tableRef,
  coordinator,
  sortClickCycle,
  listPreferences,
  isPreferencesEnabled,
  orderedColumns,
  preferredColumns,
  hiddenColumnSet,
  visibleBatchActions,
  onTableSelectionChange,
  navigationSource,
  parseNavigationParams,
  navigateToAssociation,
  navigateBack,
  isNavigationTarget,
  getNavigationFilterParam,
  isNavTarget,
  navSourceInfo,
  onAssociationNavigate,
  onNavigateBack,
  hasDetailConfig,
  enableDetailPage,
  hasBusinessKeyColumn,
  showDetailEntryColumn,
  cardTitleOpensDetail,
  importContext,
  mergedFormValues,
  enableAutoDelete,
  hasRowActions,
  primaryToolbarActions,
  secondaryToolbarActions,
  showDetailDrawer,
  currentDetailRow,
  selectedDetailId,
  detailEditMode,
  detailCreateMode,
  tableKey,
  createInitialValues,
  forceRefresh,
  detailTitle,
  showDeleteConfirm,
  deleteConfirmTitle,
  deleteConfirmMessage,
  deleteLoading,
  deleteTargetRow,
  computedActionWidth,
  getColumnWidth,
  onHeaderDragEnd,
  isColumnHidden,
  toggleColumnHidden,
  moveColumn,
  resetColumnPreferences,
  isExternallyControlled,
  isPageMode,
  isEmbeddedOrDialogMode,
  tableHeight,
  tableMaxHeight,
  isCompactMode,
  getIconComponent,
  getActionIcon,
  isMobile,
  searchPlaceholder,
  tableColumns,
  useCardView,
  effectivePaginationLayout,
  effectivePagerCount,
  showPagination,
  cardPrimaryColumn,
  cardColumns,
  cardPrimary,
  isCardSelected,
  toggleCardSelection,
  getCellDisplayValue,
  isFkColumn,
  getFkTargetObjectType,
  getFkLinkObjectType,
  getFkLinkId,
  getFkIdValue,
  getFkDetailMode,
  isTargetInSamePage,
  getFkDisplayValue,
  isBusinessKeyColumn,
  columnEnumOptions,
  getColumnEnumValues,
  loadColumnEnums,
  isBadgeColumn,
  getBadgeTagType,
  getBadgeDisplayValue,
  isDateRangeType,
  isNumberRangeType,
  getFilterWidth,
  handleRowClick,
  handleRowDblClick,
  getSortIndicatorClass,
  getSortIndicatorTitle,
  onSortIndicatorClick,
  onHeaderTitleClick,
  advancedFilterVisible,
  hiddenFilterFields,
  handleFilterChange,
  resetAdvancedFilters,
  onKeywordSearch,
  onResetFilters,
  canPerformCrud,
  canDelete,
  getFilteredToolbarActions,
  onToolbarAction,
  onBatchAction,
  handleDropdownCommand,
  onRowAction,
  hasDetailPageRoute,
  navigateToDetailPage,
  navigateToDetailPageForCreate,
  navigateToPage,
  hasCustomDialog,
  openCreateDrawer,
  openDetailDrawer,
  handleColumnLinkClick,
  handleBusinessKeyClick,
  handleFkNavigate,
  handleDetailClose,
  handleDetailCreated,
  handleDetailSaved,
  handleDetailDelete,
  openDeleteConfirm,
  executeDelete
} = useMetaListPage(props, emit, { useListActionStore })
defineExpose({
  tableRef,
  // [FIX 2026-06-29] 暴露 onRowAction 让 MOMP/GenericObjectList 等父组件可在 dblclick 时触发 action
  onRowAction,
  // [单据流 2026-11-08] 派生完成后父组件刷新列表
  refresh,
  metaConfig,
  data,
  loading,
  selectedRows,
  selectedIds,
  totalSelectedCount,
  pagination,
  sortInfo,
  defaultSort,
  filteredTotalCount,
  keyword,
  refresh: forceRefresh,
  loadList,
  resetFilters,
  /**
   * [FIX 2026-06-14] 外部设置搜索关键词 (避免 ref 通过 defineExpose 被自动 unwrap 后无法赋值)
   * AssignmentDialog 等 dialog 模式下需要外部搜索框联动 MetaListPage 内部 keyword
   */
  setKeyword(value) {
    keyword.value = value ?? ''
  },
  setContextFilters,
  clearAllSelection,
  showExportDialog,
  showImportDialog,
  showDetailDrawer,
  selectedDetailId,
  openDetailDrawer,
  navigableAssociations,
  isNavTarget,
  navigationSource,
  inlineEditMode,
  hasUnsavedChanges,
  draftValues,
  saveDraftValues,
  cancelInlineEdit,
  enableInlineEdit,
  disableInlineEdit,
  isExternallyControlled,
  addNewRow,
  getDraftCreates
})
</script>

<style scoped>
/* [FIX 2026-06-11] Unify meta-list-page as one rounded card so toolbar and table
   read as a single component instead of toolbar floating above the table.
   - .meta-list-page now owns the background + border-radius (was missing)
   - .toolbar drops its own background + border-radius and gains a divider line
   - Layout fixes from 2026-06-09 (overflow-x, min-height, position: relative,
     flex-wrap: nowrap) are preserved to keep the historical drift regression
     from recurring (see docs/lessons-learned/layout/toolbar-drift-recurrence.md). */
.meta-list-page {
  display: flex;
  flex-direction: column;
  /* [FIX 2026-06-20] 用 flex:1 + min-height:0 替代 height:100%
     在 flex 容器中 height:100% 不可靠, flex:1 让元素填满剩余空间 */
  flex: 1;
  min-height: 0;
  flex-shrink: 1;
  gap: 0;
  overflow: hidden;
  background: var(--color-bg-container);
  border-radius: var(--border-radius-md);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04);
}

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
   问题：窄屏下 overflow:hidden 让宽表格被直接裁掉，数据不可见；
         工具栏 nowrap 使按钮只能横滑，出货率低。
   [FIX 2026-10-13] 本段原先写在 .toolbar 基础样式之前，同优先级下
   被后面的 nowrap / flex:1 / flex-shrink:0 全部覆盖，实测 wrap 仍为
   nowrap、按钮溢出屏幕。故移到基础样式之后定义。
   ========================================================================== */
@media screen and (max-width: 768px) {
  .meta-list-page {
    /* 表格需要横向滚动才能读，裁切比滚动更糟 */
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
  }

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
     内容溢出，划出一条没有任何可滚动内容的滚动条。
     典型症状：备注区只有「添加备注」1 个按钮（宽约 110px，容器 340px，
     根本放不下），却出现横向滚动条并压住按钮下半部分。
     为什么用 hidden 而非 visible：flex 容器上 overflow-x:visible 会连带把
     overflow-y 变成 auto，可能在无意的纵向溢出时凭空多出滚动条。
     注意：.meta-list-page 的 overflow-x:auto 必须保留 —— 它是表格横向
     滚动的唯一来源（见上方注释），删了窄屏就读不到宽表格。 */
  .toolbar,
  .toolbar-left {
    overflow-x: hidden;
  }

  /* [窄屏搜索框被裁 2026-10-18] 让输入框吃掉整行宽度，不再被裁掉右边框。
     根因：模板给 el-input 写了内联 style="width:280px"，而基础样式
     .search-field 又是 flex-shrink:0 —— 两者叠加使输入框既固定 280px
     又拒绝收缩；390px 屏的备注区容器实测仅约 340px，扣掉工具栏 padding
     后放不下，右侧边框被 overflow-x:hidden 直接裁掉。
     为什么需要 !important：内联样式优先级高于任何非 !important 的类选择器，
     不加则这条规则完全无效。
     为什么给 min-width:0：flex 子项默认 min-width:auto，内容（el-input）过宽时
     会拒绝收缩回容器宽度，即使设了 flex:1 也压不下来。 */
  .toolbar .search-field {
    flex: 1 1 100%;
    min-width: 0;
  }

  .toolbar .search-field :deep(.el-input) {
    width: 100% !important;
  }

  /* [窄屏按钮间距 2026-10-17] 去掉 Element Plus 相邻按钮的默认 margin-left。
     根因：gap 与 EP 全局 `.el-button + .el-button { margin-left: 12px }` 叠加，
     实测相邻按钮实际间距 = 8 + 12 = 20px（不是本规则声明的 8px）。
     390px 屏下 toolbar-left 内容区实测 310px，「往来单位组」tab 的按钮组需
     108(新建往来单位组) + 20 + 48(搜索) + 20 + 48(重置) + 20 + 69(更多) = 333px
     ⇒ 「更多」被挤到第三行，同一页面里只有这一个 tab 多占一行（文案的锅被间距放大）。
     去掉冗余 margin 后按 gap 8px 计：108+8+48+8+48+8+69 = 297 ≤ 310 ⇒ 一行放下。
     仅在窄屏生效，桌面端保持原有间距。 */
  .toolbar-left :deep(.el-button + .el-button),
  .toolbar-right :deep(.el-button + .el-button) {
    margin-left: 0;
  }

  /* [窄屏工具条底部空档 2026-10-17] 空 toolbar-right 不再占一整行。
     根因（实测 390x844）：.toolbar-right 有 v-if 容器但内容可全空（inlineEditConfig 未启用
       时其下所有按钮的 v-if 均不成立）。窄屏下它和 .toolbar-left 一样是 flex:1 1 100%，
       高度为 0 却仍触发父级 gap:12px ⇒ toolbar 实测高 92px
       = padding 8 + toolbar-left 64 + gap 12 + 空 right 0 + padding 8，
       底部凭空多出 20px（12 gap + 8 padding），视觉上就是「tab 下方与列表区域距离很大」。
     桌面端无需此修：那里 toolbar-right 是 flex-shrink:0 且父级 nowrap，空元素不换行、不占高。
     :has() 不支持时规则整条失效，退回现状（仅多 12px，无功能影响）。 */
  .toolbar-right:not(:has(> *)) {
    display: none;
  }

  /* [FIX 2026-10-13] 分页器溢出到屏幕外。
     实测 374px 容器里分页器自身宽 561px，父级 nowrap + 居中导致整块
     溢出后 x=-195。改为窄屏换用更短的 layout(见 effectivePaginationLayout)，
     这里只需允许换行并居中，不再需要隐藏子块 —— 隐藏会把「共 N 条」
     也一起藏掉，用户就完全不知道总量了。 */
  .pagination-wrapper {
    flex-wrap: wrap;
    justify-content: center;
    gap: 8px;
  }

  /* [FIX 2026-10-24 窄屏分页器左侧被裁]
     实测 390 宽：el-pagination 实宽 362px（total 58 + prev 32/左距 16 + pager 216
     + next 32/左距 4），容器仅 358px；360 宽机型容器 328px ⇒ 居中溢出后
     左侧「共 282 条」被卡片裁成「2 条」。
     收紧按钮尺寸与间距（32→28、li 左右 2px→0、prev 左距 16→0、total 12px），
     实测 390 宽降到 306px、360 宽 296px（容器 328px），均可一行放下；
     320 宽再靠下面的 el-pagination 自身换行兜底。 */
  .pagination-wrapper :deep(.el-pagination) {
    /* ≤320 宽（容器 288px）时整条仍差 18px，允许自身换行并限宽，
       total 独占一行，页码组落到第二行，不再溢出到卡片外被裁。 */
    flex-wrap: wrap;
    justify-content: center;
    row-gap: 4px;
    max-width: 100%;
  }

  .pagination-wrapper :deep(.el-pagination__total) {
    font-size: 12px;
  }

  .pagination-wrapper :deep(.btn-prev) {
    margin-left: 0;
  }

  .pagination-wrapper :deep(.btn-prev),
  .pagination-wrapper :deep(.btn-next),
  .pagination-wrapper :deep(.el-pager li) {
    min-width: 28px;
    height: 28px;
    font-size: 12px;
  }

  .pagination-wrapper :deep(.el-pager li) {
    margin: 0;
  }
}

.filter-toggle-icon {
  margin-left: 2px;
  transition: transform 0.25s ease;

  &.rotated {
    transform: rotate(180deg);
  }
}

.advanced-filter-panel {
  padding: var(--spacing-sm) var(--spacing-md);
  background: var(--color-bg-light);
  border-radius: 0 0 var(--border-radius-md) var(--border-radius-md);
  border-top: 1px solid var(--color-border-light, #eee);
  width: 100%;
  box-sizing: border-box;
  overflow-x: auto;
  /* [FIX 2026-06-20 T-2026-06-20-002] 限制高度 + 内部滚动 (解决"过滤区域没下限"问题: 内容多时撑很长) */
  max-height: 240px;
  overflow-y: auto;
  /* [FIX 2026-06-20 T-2026-06-20-002] Sticky filter (SAP Dynamic Page Layout) - 滚动时吸顶在 toolbar 下方 */
  position: sticky;
  top: 44px;
  z-index: 9;

  :deep(.el-form) {
    flex-wrap: wrap;
  }

  :deep(.el-form-item) {
    margin-bottom: 4px;
    margin-right: var(--spacing-md);
  }

  :deep(.el-form-item__label) {
    font-size: var(--font-size-sm, 13px);
    color: var(--color-text-secondary, #666);
  }
}

.slide-expand-enter-active,
.slide-expand-leave-active {
  transition: all 0.3s ease;
  overflow: hidden;
}

.slide-expand-enter-from,
.slide-expand-leave-to {
  opacity: 0;
  max-height: 0;
  padding-top: 0;
  padding-bottom: 0;
}

.slide-expand-enter-to,
.slide-expand-leave-from {
  opacity: 1;
  max-height: 120px;
}

.table-section {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  min-height: 0;
}

.table-wrapper {
  flex: 1;
  min-height: 0;
}

/* ==========================================================================
   [2026-10-13 移动端] 卡片列表
   替代 el-table 在窄屏的渲染。键值行用 dl/dt/dd 语义(标题-值对)，
   label 固定 88px 左对齐，value 占据剩余宽度并允许换行——长文本不再被
   裁切或叠字。整卡可点区域留给标题与行菜单，不给整卡绑点击，避免与
   勾选框、行内链接冲突。
   ========================================================================== */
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

/* [MOMP 2026-08-30] 空态提示：未选择范围时给出明确指示 */
.list-empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 32px 16px;
  gap: 8px;
  color: var(--color-text-tertiary);
}

.list-empty-state .list-empty-icon {
  color: var(--color-text-quaternary, #c0c4cc);
}

.list-empty-state .list-empty-title {
  font-size: var(--font-size-sm);
  color: var(--color-text-secondary);
}

.list-empty-state .list-empty-hint {
  font-size: var(--font-size-sm);
  color: var(--color-text-tertiary);
}

.custom-table {
  height: 100%;
}

:deep(.el-table .el-table__header th .cell) {
  white-space: nowrap;
  overflow: visible;
}

:deep(.el-table .el-table__header th) {
  overflow: visible;
}

:deep(.action-column) {
  white-space: nowrap;
  overflow: visible;
}

:deep(.action-column .cell) {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: var(--spacing-xs);
  overflow: visible;
}

.pagination-wrapper {
  display: flex;
  justify-content: flex-end;
  padding: var(--spacing-md);
  background: transparent;
  border-top: 1px solid var(--color-border-light, #ebeef5);
  flex-shrink: 0;
  margin-top: auto;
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

.column-header {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
}

.column-header.is-immutable .column-title {
  color: #909399;
}

.column-title {
  display: flex;
  align-items: center;
  gap: 4px;
}

/* [FIX 2026-06-10] 可排序列名加 cursor 提示 + 颜色变化 */
.column-title.is-sortable {
  cursor: pointer;
  user-select: none;
  transition: color 0.15s ease;
}
.column-title.is-sortable:hover {
  color: var(--color-primary);
}

/* [FIX 2026-06-10] 排序指示器: 双箭头三态 */
/* [UX 2026-06-21] 默认隐藏，hover 列头时显示，激活态常驻 */
.sort-indicator {
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  margin-left: 2px;
  cursor: pointer;
  user-select: none;
  line-height: 1;
  gap: 0;
  flex-shrink: 0;
  opacity: 0;
  transition: opacity 0.15s ease, color 0.15s ease;
}
/* hover 列头时显示排序图标 */
.column-header:hover .sort-indicator {
  opacity: 1;
}
/* hover 列头时显示过滤图标 (子组件 TableHeaderFilter) */
.column-header:hover :deep(.filter-trigger) {
  opacity: 0.6;
}
/* 过滤激活态：常驻显示，不受 hover 影响 */
.column-header :deep(.filter-trigger.is-active) {
  opacity: 1;
}
/* hover 图标本身：全显 + 背景 */
.column-header :deep(.filter-trigger:hover) {
  opacity: 1;
  background-color: rgba(64, 158, 255, 0.15);
}
/* 排序激活态：常驻显示，不受 hover 影响 */
.sort-indicator.is-asc,
.sort-indicator.is-desc {
  opacity: 1;
}
.sort-indicator .sort-icon {
  font-size: 11px;
  height: 7px;
  width: 11px;
  color: #c0c4cc;
  transition: color 0.15s ease;
}
.sort-indicator:hover .sort-icon {
  color: var(--color-primary);
}
.sort-indicator.is-asc .sort-icon--asc {
  color: var(--color-primary);
}
.sort-indicator.is-desc .sort-icon--desc {
  color: var(--color-primary);
}
.sort-indicator.is-asc .sort-icon--desc,
.sort-indicator.is-desc .sort-icon--asc {
  color: #e4e7ed;
}

.immutable-icon {
  color: #c0c4cc;
  font-size: 12px;
}

.action-buttons {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: 4px;
  flex-wrap: nowrap;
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

.ellipsis-text {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 不可编辑单元格在编辑模式下的样式 */
:deep(.el-table--inline-edit-mode) .cell-is-immutable {
  background-color: #f5f7fa !important;
  color: #909399;
}

:deep(.el-table--inline-edit-mode) .cell-is-immutable:hover {
  background-color: #ebeef5 !important;
}

.bk-link {
  /* 业务键链接：与原版一致使用黑色文本，hover 用 primary 强调 */
  color: var(--color-text-primary);
  cursor: pointer;
  transition: color 0.15s ease, text-decoration 0.15s ease;
}

.bk-link:hover {
  color: var(--color-primary);
  text-decoration: underline;
}

/* [FIX 2026-06-16] 业务键(主key) 高亮：YonDesign primary 橙色，font-weight 500 */
.bk-link--primary {
  color: var(--color-primary);
  font-weight: 500;
}

.bk-link--primary:hover {
  color: var(--color-primary-hover);
  text-decoration: underline;
}

.bk-empty {
  color: var(--color-text-tertiary);
}

/* ======== compact mode styles ========
   [FIX 2026-06-11] compact mode keeps the unified card look but with
   tighter padding. Container background and toolbar divider line are
   preserved (no card-vs-card visual jump when toggling displayMode).
   Embedded/dialog use cases drop the outer shadow to avoid double cards. */
.meta-list-page--compact {
  height: auto;
  box-shadow: none;

  .toolbar {
    padding: var(--spacing-xs) var(--spacing-sm);
  }

  /* [FIX 2026-10-14 embedded 模式分页器被顶出视口]
     原 flex:none → table-section 取 el-table 的 max-height 固定 420px，
     遇到同页还有其它固定高区块时必然放不下：审计日志页概览区 326~385px，
     900px 视口下 768-326-420 = 22px 余量，meta-list-page 被压到 283px
     而内容 513px → 溢出 230px 把 49px 分页器顶到视口外（360px 屏需下滚 173px）。
     改 0 1 auto：仍不主动拉伸（保持 compact 紧凑观感），但允许在空间
     不足时收缩，溢出归零、分页器常驻底部。min-height 保底避免被压成 0。 */
  .table-section {
    flex: 0 1 auto;
    min-height: 160px;
  }

  .pagination-wrapper {
    padding: var(--spacing-sm) var(--spacing-md);
    background: transparent;
  }

  :deep(.el-table) {
    font-size: 13px;

    .el-table__header th {
      padding: 8px 0;
    }

    .el-table__body td {
      padding: 6px 0;
    }
  }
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
</style>
