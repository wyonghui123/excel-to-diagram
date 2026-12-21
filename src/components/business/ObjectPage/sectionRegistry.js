/**
 * 详情分区渲染注册表（F13-3）。
 *
 * 目标：把 `section.type → 组件` 与 `section.type → prop 集合` 从
 * ObjectPageContent 的 v-if 链里抽出来，成为单一扩展点。
 * 新增一种分区类型只需改本文件两处（SECTION_COMPONENTS + buildSectionProps），
 * 不再改动 ObjectPageContent 模板。
 *
 * 零回归边界：
 *   · buildSectionProps 是**逐 type 显式白名单**，不使用 `$attrs` 透传；
 *     未声明的 prop 不会灌进子组件（readonly_aggregate 不接收 section，与现状一致）。
 *   · 未知 type 的兜底由调用方决定：顶层 section 兜底 FieldGroupSection（对应原 v-else），
 *     main_content 内层兜底 null（对应原 v-if 链无 else）。
 */

import FieldGroupSection from './FieldGroupSection.vue'
import AssociationSection from './AssociationSection.vue'
import AttachmentSection from './AttachmentSection.vue'
import HistorySection from './HistorySection.vue'
import ReadonlyAggregateSection from '../ReadonlyAggregateSection/ReadonlyAggregateSection.vue'
import RemoteTableSection from '../RemoteTableSection/RemoteTableSection.vue'
import RemoteHierarchyTree from '../RemoteHierarchyTree/RemoteHierarchyTree.vue'

/** main_content 内层只可能是这几种（其余类型在本层原本不渲染）。 */
export const MAIN_CONTENT_SECTION_TYPES = Object.freeze([
  'standard',
  'association',
  'annotation',
  'attachment',
  'history',
  'remote_table',
  'remote_tree'
])

export const SECTION_COMPONENTS = Object.freeze({
  standard: FieldGroupSection,
  association: AssociationSection,
  annotation: AssociationSection,
  attachment: AttachmentSection,
  history: HistorySection,
  readonly_aggregate: ReadonlyAggregateSection,
  remote_table: RemoteTableSection,
  remote_tree: RemoteHierarchyTree
})

/**
 * type → 组件。
 *
 * @param {Object} section 分区声明
 * @param {{ fallback?: Object|null, allowed?: string[]|null }} [options]
 *   fallback：未命中时的兜底组件（顶层为 FieldGroupSection，main_content 为 null）
 *   allowed：命中白名单之外的 type 直接返回 null（保持原“不渲染”行为）
 * @returns {Object|null} 组件或 null
 */
export function resolveSectionComponent(section, { fallback = FieldGroupSection, allowed = null } = {}) {
  const type = section && section.type
  if (allowed && !allowed.includes(type)) return null
  return SECTION_COMPONENTS[type] || fallback
}

/**
 * 逐 type 生成子组件 prop（含事件监听，Vue 通过 onXxx 键绑定）。
 *
 * @param {Object} section 分区声明
 * @param {Object} ctx 渲染上下文（字段/对象/表单态 + handlers）
 * @returns {Object} 传给 <component :is> 的 v-bind 对象
 */
export function buildSectionProps(section, ctx) {
  const {
    objectType,
    objectId,
    formData,
    fieldDefs,
    editing,
    valueHelpFieldKeys,
    enumFieldKeys,
    cardSize,
    formRenderKey,
    isCascadeField,
    getCascadeParent,
    uiConfig,
    parentObjectType,
    resolveEndpoint,
    handlers = {}
  } = ctx

  const standardProps = {
    section,
    formData,
    fieldDefs,
    editing,
    valueHelpFieldKeys,
    enumFieldKeys,
    objectType,
    objectId,
    objectMeta: uiConfig || null,
    cardSize,
    formRenderKey,
    isCascadeField,
    getCascadeParent,
    onFieldUpdate: handlers.onFieldUpdate,
    onFieldDisplayUpdate: handlers.onFieldDisplayUpdate,
    onOutMapping: handlers.onOutMapping
  }

  switch (section && section.type) {
    case 'standard':
      return standardProps
    case 'association':
    case 'annotation':
      return {
        section,
        objectType,
        objectId,
        editing,
        uiConfig,
        onRequestEdit: handlers.onRequestEdit,
        onOpenAssign: handlers.onOpenAssign,
        onRefresh: handlers.onRefresh,
        onEmbeddedAction: handlers.onEmbeddedAction
      }
    case 'attachment':
      return { section, objectType, objectId }
    case 'history':
      return {
        objectType,
        objectId,
        parentObjectType: (section && section.parentObjectType) || parentObjectType,
        parentObjectId: (section && section.parentObjectId) || objectId
      }
    case 'readonly_aggregate': {
      // 该组件不接收 section（与改造前一致，避免多余属性落到根 DOM）
      const props = {
        endpoint: resolveEndpoint(section),
        fetchFn: (section.props && section.props.fetchFn) || null
      }
      // [OM-UI-P0 2026-12-19] 仅在声明 params_from_context 时追加，旧对象 prop 集合逐字不变
      if (section.props && section.props.paramsFromContext) {
        props.paramsFromContext = section.props.paramsFromContext
      }
      // [OM-UI-P2] 口径/来源追溯声明透传（未声明时不注入，旧对象 prop 集合逐字不变）
      if (section.props && section.props.traceSpec) {
        props.traceSpec = section.props.traceSpec
      }
      return props
    }
    case 'remote_table':
      return {
        section,
        objectType,
        objectId,
        parentData: formData || {},
        onRefresh: handlers.onRefresh
      }
    case 'remote_tree': {
      const props = section.props || {}
      return {
        source: props.source || {},
        params: props.params || {},
        scopeKey: props.scopeKey || (section && section.key) || 'remote_tree',
        readonly: props.readonly !== false,
        selectable: props.selectable !== false,
        paramsFromContext: props.paramsFromContext || null
      }
    }
    default:
      // 顶层未知 type 走兜底 FieldGroupSection，props 与 standard 一致（对应原 v-else）
      return standardProps
  }
}
