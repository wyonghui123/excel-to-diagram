<!--
  MetaListTableCell - MetaListPage 表格单元格默认渲染
  [2026-12-05 前端分层] 从 MetaListPage.vue 模板 479-559 行拆出。
  注意：cell-* 具名插槽由父组件逐级透传，保证祖父级自定义渲染不丢失。
-->
<template>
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
    <!-- [N2] 声明 renderer 的列由注册表渲染；未声明/未命中回落原 v-if 链 -->
    <component
      v-if="getCellRenderer(column)"
      :is="getCellRenderer(column)"
      :value="getCellValue(row, column.prop)"
      :row="row"
      :column="column"
    />
    <FkLinkField
      v-else-if="isFkColumn(column)"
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

    <!-- [PII 2026-12-14] 敏感列：展示后端掩码值，具备权限时可单次揭示 -->
    <PiiRevealValue
      v-else-if="isPiiColumn(column)"
      :object-type="objectType || ''"
      :record-id="row[rowKeyProp]"
      :field-key="column.prop"
      :field="column"
      :object-meta="objectMeta"
      :label="column.label"
      :value="getCellDisplayValue(row, column)"
    />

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

<script setup>
import { formatDate } from '@/composables/useMetaList'
import InlineEditCell from './InlineEditCell.vue'
import FkLinkField from '@/components/business/FkLinkField/FkLinkField.vue'
import { resolveCellRendererFor } from './cellRenderers'
import PiiRevealValue from '@/components/business/PiiReveal/PiiRevealValue.vue'
import { isMaskedPiiField } from '@/utils/piiField'
import { computed } from 'vue'

/** [PII 2026-12-14] 列声明 semantics.pii.mask 时按敏感列渲染（揭示入口按权限出现） */
function isPiiColumn(column) {
  return isMaskedPiiField(column)
}

/** [N2] 渲染器闸门：仅显式开启的列表壳才消费 renderer，复用方默认关闭 */
function getCellRenderer(column) {
  return resolveCellRendererFor(column, props.cellRenderers)
}

defineOptions({ name: 'MetaListTableCell' })

const props = defineProps({
  /** [N2] 单元格渲染器闸门；默认关闭，只有元数据列表壳显式开启 */
  cellRenderers: { type: Boolean, default: false },
  row: { type: Object, required: true },
  column: { type: Object, required: true },
  /** [PII 2026-12-14] 揭示接口需要的对象类型与主键字段名 */
  objectType: { type: String, default: '' },
  /** [D14-11] 对象级元数据（含 semantics.pii.reveal_permission） */
  objectMeta: { type: Object, default: null },
  rowKey: { type: String, default: 'id' },
  inlineEditMode: Boolean,
  inlineEditConfig: { type: Object, default: null },
  isExternallyControlled: Boolean,
  getFieldEditConfig: Function,
  getCellValue: Function,
  isCellEditable: Function,
  isEditing: Function,
  isHovered: Function,
  setHoveredCell: Function,
  clearHoveredCell: Function,
  startEditCell: Function,
  finishEditCell: Function,
  updateDraftValue: Function,
  isFkColumn: Function,
  getFkIdValue: Function,
  getFkDisplayValue: Function,
  getFkTargetObjectType: Function,
  getFkLinkObjectType: Function,
  getFkLinkId: Function,
  getFkDetailMode: Function,
  isEmbeddedOrDialogMode: Boolean,
  handleFkNavigate: Function,
  handleColumnLinkClick: Function,
  isBusinessKeyColumn: Function,
  handleBusinessKeyClick: Function,
  isBadgeColumn: Function,
  getBadgeTagType: Function,
  getBadgeDisplayValue: Function,
  getCellDisplayValue: Function,
})

/** 揭示行键：默认 id（BO 通用主键），列表自定义 rowKey 时跟随 */
const rowKeyProp = computed(() => props.rowKey || 'id')
</script>

<style scoped>
.ellipsis-text {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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
</style>