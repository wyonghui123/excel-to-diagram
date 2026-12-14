<template>
  <div class="meta-board-view" data-test="meta-board-view">
    <div v-if="showTruncated" class="meta-board-view__hint" data-test="board-truncated">
      已加载 {{ rows.length }} 条 / 共 {{ total }} 条，请收窄筛选以显示全部
    </div>
    <div v-if="loading" class="meta-board-view__loading" v-loading="loading" />
    <div v-else class="meta-board-view__columns">
      <section
        v-for="column in visibleColumns"
        :key="column.value"
        class="board-column"
        :class="{ 'board-column--drop': dropTarget === column.value }"
        data-test="board-column"
        :data-column="column.value"
        @dragover.prevent="onDragOver(column)"
        @dragleave="onDragLeave(column)"
        @drop.prevent="onDrop(column)"
      >
        <header class="board-column__header">
          <span class="board-column__label">{{ column.label }}</span>
          <span class="board-column__count" data-test="board-column-count">
            {{ countOf(column.value) }}
          </span>
        </header>
        <div class="board-column__body">
          <article
            v-for="row in rowsOf(column.value)"
            :key="row[rowKey]"
            class="board-card"
            :class="{ 'board-card--dragging': draggingKey === row[rowKey] }"
            :draggable="canDrag(row)"
            data-test="board-card"
            :data-row-id="row[rowKey]"
            @dragstart="onDragStart(row)"
            @dragend="onDragEnd"
            @click="$emit('card-click', row)"
          >
            <div class="board-card__title">{{ cardTitle(row) }}</div>
            <div class="board-card__fields">
              <span
                v-for="field in cardFields"
                :key="field.prop"
                class="board-card__field"
              >
                <span class="board-card__field-label">{{ field.label }}</span>
                <span class="board-card__field-value">{{ cardValue(row, field) }}</span>
              </span>
            </div>
            <div v-if="moveTargets(row).length" class="board-card__actions" @click.stop>
              <el-dropdown trigger="click" placement="bottom-end" @command="(to) => requestMove(row, to)">
                <el-button link type="primary" size="small" data-test="board-move-menu">
                  移动到…
                </el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item
                      v-for="target in moveTargets(row)"
                      :key="target.value"
                      :command="target.value"
                      :data-test="`board-move-${target.value}`"
                    >
                      {{ target.label }}
                    </el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </article>
          <div v-if="!rowsOf(column.value).length" class="board-column__empty">暂无卡片</div>
        </div>
      </section>

      <section
        v-for="column in collapsedColumnsVisible"
        :key="`collapsed-${column.value}`"
        class="board-column board-column--collapsed"
        data-test="board-column-collapsed"
        :data-column="column.value"
        @click="expand(column.value)"
      >
        <span class="board-column__collapsed-label">{{ column.label }}</span>
        <span class="board-column__count">{{ countOf(column.value) }}</span>
        <span class="board-column__expand">展开</span>
      </section>
    </div>
  </div>
</template>

<script setup>
/**
 * MetaBoardView - 通用看板视图（分组列 = 枚举值）
 *
 * [B2 §5.3 ②③ 2026-12-14] 约束（spec §4.3）：
 * - B1 单份数据：消费列表 data，不重新请求；
 * - B2 掩码：卡片值直接用后端下发（已掩码），前端不二次脱敏；
 * - B3 拖拽 = 动作：调用既有 action id，成功局部更新、失败回滚 + 错误提示；
 * - B4 键盘等价：卡片「移动到…」菜单与拖拽走同一动作；
 * - B11 呈现不判业务：可拖拽只消费 available_actions。
 */
import { computed, ref } from 'vue'
import boService from '@/services/meta/boService'
import { useCrudMessage } from '@/composables/useCrudMessage'
import {
  formatCardValue,
  groupRowsByField,
  isRowActionEnabled,
  resolveCardTitle
} from '@/services/meta/listViewService'

defineOptions({ name: 'MetaBoardView' })

const props = defineProps({
  objectType: { type: String, required: true },
  /** 列定义 [{value,label,color,order}]（来自枚举 + column_order） */
  columns: { type: Array, default: () => [] },
  /** 已掩码的列表行（与表格同一份数据） */
  rows: { type: Array, default: () => [] },
  /** [{prop,label,type,format,enum_values}]（引用 list.columns） */
  cardFields: { type: Array, default: () => [] },
  groupField: { type: String, required: true },
  /** {action, field, idField} | null；null ⇒ 只读看板 */
  move: { type: Object, default: null },
  /** 仅布局折叠的列值（不参与业务判定） */
  collapsed: { type: Array, default: () => [] },
  rowKey: { type: String, default: 'id' },
  titleField: { type: String, default: '' },
  loading: { type: Boolean, default: false },
  total: { type: Number, default: 0 }
})

const emit = defineEmits(['card-click', 'move', 'column-collapse'])

const message = useCrudMessage()

const expandedCollapsed = ref([])
const draggingKey = ref(null)
const dropTarget = ref(null)

const showTruncated = computed(() => props.total > props.rows.length)

const groups = computed(() => groupRowsByField(props.rows, props.groupField))

const collapsedColumnsVisible = computed(() => props.columns.filter(
  (column) => props.collapsed.includes(column.value)
  && !expandedCollapsed.value.includes(column.value)
))

const visibleColumns = computed(() => props.columns.filter(
  (column) => !props.collapsed.includes(column.value)
  || expandedCollapsed.value.includes(column.value)
))

function countOf(value) {
  return groups.value.get(value)?.length || 0
}

function rowsOf(value) {
  return groups.value.get(value) || []
}

function cardValue(row, field) {
  return formatCardValue(row, field)
}

function cardTitle(row) {
  return resolveCardTitle(row, props.cardFields, props.titleField)
}

function canDrag(row) {
  if (!props.move) return false
  return isRowActionEnabled(row, props.move.action)
}

function moveTargets(row) {
  if (!props.move || !canDrag(row)) return []
  const current = row[props.groupField]
  return props.columns.filter((column) => column.value !== current)
}

function onDragStart(row) {
  if (!canDrag(row)) return
  draggingKey.value = row[props.rowKey]
}

function onDragEnd() {
  draggingKey.value = null
  dropTarget.value = null
}

function onDragOver(column) {
  if (draggingKey.value === null) return
  dropTarget.value = column.value
}

function onDragLeave(column) {
  if (dropTarget.value === column.value) dropTarget.value = null
}

function onDrop(column) {
  const key = draggingKey.value
  dropTarget.value = null
  draggingKey.value = null
  if (key === null || key === undefined) return
  const row = props.rows.find((item) => item[props.rowKey] === key)
  if (!row || row[props.groupField] === column.value) return
  requestMove(row, column.value)
}

function expand(value) {
  if (!expandedCollapsed.value.includes(value)) {
    expandedCollapsed.value = [...expandedCollapsed.value, value]
  }
  emit('column-collapse', { value, collapsed: false })
}

async function requestMove(row, to) {
  if (!props.move || !to || row[props.groupField] === to) return
  if (!isRowActionEnabled(row, props.move.action)) return
  const previous = row[props.groupField]
  const payload = { [props.move.field]: to }
  if (props.move.idField) payload[props.move.idField] = [row[props.rowKey]]
  // 乐观更新：失败回滚到原位（B3）
  row[props.groupField] = to
  try {
    const result = await boService.executeAction(
      props.objectType, row[props.rowKey], props.move.action, payload)
    if (result && result.success === false) {
      row[props.groupField] = previous
      message.error('移动失败', result)
      emit('move', { row, from: previous, to, success: false })
      return
    }
    message.stateChanged('移动', '卡片')
    emit('move', { row, from: previous, to, success: true })
  } catch (error) {
    row[props.groupField] = previous
    message.error('移动失败', error)
    emit('move', { row, from: previous, to, success: false })
  }
}
</script>

<style scoped>
.meta-board-view {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.meta-board-view__hint {
  padding: var(--spacing-xs) var(--spacing-md);
  font-size: var(--font-size-sm);
  color: var(--color-text-tertiary);
  background: var(--color-bg-container);
  border-bottom: 1px solid var(--color-border-light, #ebeef5);
}

.meta-board-view__loading {
  flex: 1;
  min-height: 160px;
}

.meta-board-view__columns {
  flex: 1;
  min-height: 0;
  display: flex;
  gap: var(--spacing-sm);
  padding: var(--spacing-sm);
  overflow-x: auto;
}

.board-column {
  flex: 0 0 240px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  background: var(--color-fill-light, #f5f7fa);
  border-radius: var(--border-radius-md);
  border: 1px solid transparent;
}

.board-column--drop {
  border-color: var(--color-primary, #409eff);
}

.board-column--collapsed {
  flex: 0 0 32px;
  align-items: center;
  justify-content: flex-start;
  padding: var(--spacing-xs) 4px;
  cursor: pointer;
  writing-mode: vertical-rl;
  gap: 4px;
}

.board-column__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: var(--spacing-xs) var(--spacing-sm);
  font-size: var(--font-size-sm);
  font-weight: 600;
  color: var(--color-text-secondary);
}

.board-column__count {
  min-width: 20px;
  padding: 0 6px;
  border-radius: 10px;
  background: var(--color-bg-container);
  color: var(--color-text-tertiary);
  font-size: 12px;
  text-align: center;
}

.board-column__body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 0 var(--spacing-xs) var(--spacing-xs);
  display: flex;
  flex-direction: column;
  gap: var(--spacing-xs);
}

.board-card {
  padding: var(--spacing-sm);
  background: var(--color-bg-container);
  border-radius: var(--border-radius-sm, 4px);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.05);
  cursor: pointer;
}

.board-card[draggable='true'] {
  cursor: grab;
}

.board-card--dragging {
  opacity: 0.5;
}

.board-card__title {
  font-size: var(--font-size-sm);
  font-weight: 600;
  margin-bottom: var(--spacing-xs);
  color: var(--color-text-primary);
}

.board-card__fields {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.board-card__field {
  display: flex;
  justify-content: space-between;
  gap: var(--spacing-xs);
  font-size: 12px;
}

.board-card__field-label {
  color: var(--color-text-tertiary);
}

.board-card__field-value {
  color: var(--color-text-secondary);
  text-align: right;
  word-break: break-all;
}

.board-card__actions {
  margin-top: var(--spacing-xs);
  text-align: right;
}

.board-column__empty {
  padding: var(--spacing-sm);
  text-align: center;
  font-size: var(--font-size-sm);
  color: var(--color-text-tertiary);
}

.board-column__collapsed-label,
.board-column__expand {
  font-size: 12px;
  color: var(--color-text-secondary);
}
</style>
