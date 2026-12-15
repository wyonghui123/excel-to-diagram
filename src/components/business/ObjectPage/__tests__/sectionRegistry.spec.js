import { describe, it, expect, vi } from 'vitest'
import {
  MAIN_CONTENT_SECTION_TYPES,
  SECTION_COMPONENTS,
  buildSectionProps,
  resolveSectionComponent
} from '../sectionRegistry'
import FieldGroupSection from '../FieldGroupSection.vue'
import AssociationSection from '../AssociationSection.vue'
import AttachmentSection from '../AttachmentSection.vue'
import HistorySection from '../HistorySection.vue'
import ReadonlyAggregateSection from '../../ReadonlyAggregateSection/ReadonlyAggregateSection.vue'

function makeCtx(overrides = {}) {
  const handlers = {
    onFieldUpdate: vi.fn(),
    onFieldDisplayUpdate: vi.fn(),
    onOutMapping: vi.fn(),
    onRequestEdit: vi.fn(),
    onOpenAssign: vi.fn(),
    onRefresh: vi.fn(),
    onEmbeddedAction: vi.fn()
  }
  return {
    objectType: 'purchase_order',
    objectId: 9,
    formData: { status: 'draft' },
    fieldDefs: { status: { type: 'string' } },
    editing: true,
    valueHelpFieldKeys: new Set(['supplier_id']),
    enumFieldKeys: new Set(['status']),
    cardSize: 'sm',
    formRenderKey: 3,
    isCascadeField: () => false,
    getCascadeParent: () => null,
    uiConfig: { x: 1 },
    parentObjectType: 'purchase_order',
    resolveEndpoint: () => '/api/v2/aggregate/po',
    handlers,
    ...overrides
  }
}

const STANDARD_KEYS = [
  'section', 'formData', 'fieldDefs', 'editing', 'valueHelpFieldKeys', 'enumFieldKeys',
  'objectType', 'objectId', 'objectMeta', 'cardSize', 'formRenderKey', 'isCascadeField',
  'getCascadeParent', 'onFieldUpdate', 'onFieldDisplayUpdate', 'onOutMapping'
].sort()

describe('sectionRegistry 组件解析（F13-3）', () => {
  it('六种可注册 type 解析到预期组件', () => {
    expect(resolveSectionComponent({ type: 'standard' })).toBe(FieldGroupSection)
    expect(resolveSectionComponent({ type: 'association' })).toBe(AssociationSection)
    expect(resolveSectionComponent({ type: 'annotation' })).toBe(AssociationSection)
    expect(resolveSectionComponent({ type: 'attachment' })).toBe(AttachmentSection)
    expect(resolveSectionComponent({ type: 'history' })).toBe(HistorySection)
    expect(resolveSectionComponent({ type: 'readonly_aggregate' })).toBe(ReadonlyAggregateSection)
  })

  it('顶层未知 type 兜底 FieldGroupSection（对应原 v-else）', () => {
    expect(resolveSectionComponent({ type: 'mystery' })).toBe(FieldGroupSection)
    expect(resolveSectionComponent({})).toBe(FieldGroupSection)
  })

  it('main_content 内层未知/越界 type 返回 null（对应原 v-if 链无 else）', () => {
    expect(resolveSectionComponent({ type: 'mystery' }, { fallback: null, allowed: MAIN_CONTENT_SECTION_TYPES })).toBeNull()
    expect(resolveSectionComponent({ type: 'readonly_aggregate' }, { fallback: null, allowed: MAIN_CONTENT_SECTION_TYPES })).toBeNull()
    expect(resolveSectionComponent({ type: 'standard' }, { fallback: null, allowed: MAIN_CONTENT_SECTION_TYPES })).toBe(FieldGroupSection)
    expect(resolveSectionComponent({ type: 'history' }, { fallback: null, allowed: MAIN_CONTENT_SECTION_TYPES })).toBe(HistorySection)
  })

  it('SECTION_COMPONENTS 覆盖白名单全部类型', () => {
    MAIN_CONTENT_SECTION_TYPES.forEach((type) => {
      expect(SECTION_COMPONENTS[type]).toBeTruthy()
    })
  })
})

describe('sectionRegistry prop 白名单（等价性契约）', () => {
  it('standard：16 个 prop，集合与改造前模板逐项一致（+objectMeta 透传 PII 对象元数据）', () => {
    const ctx = makeCtx()
    const section = { key: 'base', type: 'standard' }
    const props = buildSectionProps(section, ctx)
    expect(Object.keys(props).sort()).toEqual(STANDARD_KEYS)
    expect(props.section).toBe(section)
    expect(props.formData).toBe(ctx.formData)
    expect(props.objectId).toBe(9)
    expect(props.editing).toBe(true)
    expect(props.objectMeta).toBe(ctx.uiConfig)
  })

  it('association/annotation：9 个 prop，含 4 个事件监听', () => {
    const ctx = makeCtx()
    const section = { key: 'lines', type: 'association' }
    const props = buildSectionProps(section, ctx)
    expect(Object.keys(props).sort()).toEqual([
      'section', 'objectType', 'objectId', 'editing', 'uiConfig',
      'onRequestEdit', 'onOpenAssign', 'onRefresh', 'onEmbeddedAction'
    ].sort())
    expect(buildSectionProps({ key: 'a', type: 'annotation' }, ctx).section).toBeTruthy()
  })

  it('history：不传 section（与改造前一致），parent 字段带回退', () => {
    const ctx = makeCtx()
    const props = buildSectionProps({ key: 'audit', type: 'history' }, ctx)
    expect(Object.keys(props).sort()).toEqual([
      'objectType', 'objectId', 'parentObjectType', 'parentObjectId'
    ].sort())
    expect(props.parentObjectType).toBe('purchase_order')
    expect(props.parentObjectId).toBe(9)

    const explicit = buildSectionProps(
      { key: 'audit', type: 'history', parentObjectType: 'invoice', parentObjectId: 77 },
      ctx
    )
    expect(explicit.parentObjectType).toBe('invoice')
    expect(explicit.parentObjectId).toBe(77)
  })

  it('attachment：只有 3 个 prop', () => {
    const props = buildSectionProps({ key: 'files', type: 'attachment' }, makeCtx())
    expect(Object.keys(props).sort()).toEqual(['objectId', 'objectType', 'section'].sort())
  })

  it('readonly_aggregate：只有 endpoint/fetchFn，不带 section', () => {
    const props = buildSectionProps(
      { key: 'kpi', type: 'readonly_aggregate', props: { fetchFn: () => null } },
      makeCtx()
    )
    expect(Object.keys(props).sort()).toEqual(['endpoint', 'fetchFn'].sort())
    expect(props.section).toBeUndefined()
    expect(props.endpoint).toBe('/api/v2/aggregate/po')
    expect(typeof props.fetchFn).toBe('function')
  })

  it('未知 type 走 standard prop 集合（对应原 v-else FieldGroupSection）', () => {
    const props = buildSectionProps({ key: 'x', type: 'mystery' }, makeCtx())
    expect(Object.keys(props).sort()).toEqual(STANDARD_KEYS)
  })

  it('事件监听转发：onFieldUpdate / onOpenAssign 落到 ctx.handlers', () => {
    const ctx = makeCtx()
    const standard = buildSectionProps({ key: 'base', type: 'standard' }, ctx)
    standard.onFieldUpdate({ key: 'status', value: 'approved' })
    expect(ctx.handlers.onFieldUpdate).toHaveBeenCalledWith({ key: 'status', value: 'approved' })

    const assoc = buildSectionProps({ key: 'lines', type: 'association' }, ctx)
    assoc.onOpenAssign({ objectType: 'supplier' })
    expect(ctx.handlers.onOpenAssign).toHaveBeenCalledWith({ objectType: 'supplier' })
    assoc.onEmbeddedAction({ action: 'approve' }, { key: 'lines' })
    expect(ctx.handlers.onEmbeddedAction).toHaveBeenCalledWith(
      { action: 'approve' },
      { key: 'lines' }
    )
  })
})
