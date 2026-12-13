/**
 * detailSections.conditions.spec.js - 详情分区补链 field_states（13.10 B5 补链）
 *
 * 契约：后端 detail.sections[].field_states 经 buildDetailSections 重新拼装分区后
 *       必须挂到带字段组的分区上，FieldGroupSection 才能消费 visible_when；
 *       未声明 field_states 时不得新增该键（渲染与旧版逐字一致）。
 */
import { describe, it, expect } from 'vitest'
import { buildDetailSections } from '@/components/business/DetailPage/detailSections'

const FIELD_STATES = {
  reason: { visible_when: { field: 'status', equals: 'rejected' } }
}

function build(entityMeta) {
  return buildDetailSections({
    entityMeta,
    effectiveMode: 'view',
    id: '1',
    internalEditing: false,
    data: { status: 'rejected' },
    hasAuditAspect: false,
    isSystemField: () => false,
    authStore: { hasPermission: () => false }
  })
}

function baseMeta(extra = {}) {
  return {
    fields: [],
    ui_view_config: {
      detail: {
        facets: [
          { id: 'base', type: 'fieldGroup', title: '基本信息', fields: ['status', 'reason'] }
        ]
      }
    },
    ...extra
  }
}

describe('buildDetailSections - field_states 补链', () => {
  it('后端声明 field_states 时挂到带字段组的分区', () => {
    const sections = build(baseMeta({
      detail: {
        sections: [
          { key: 'base', fields: ['status', 'reason'], field_states: FIELD_STATES }
        ]
      }
    }))
    const withGroups = sections.find(s => Array.isArray(s.fieldGroups) && s.fieldGroups.length)
    expect(withGroups).toBeDefined()
    expect(withGroups.field_states).toEqual(FIELD_STATES)
  })

  it('未声明 field_states 时不新增该键', () => {
    const sections = build(baseMeta({
      detail: {
        sections: [{ key: 'base', fields: ['status', 'reason'], field_labels: { reason: '原因' } }]
      }
    }))
    const withGroups = sections.find(s => Array.isArray(s.fieldGroups) && s.fieldGroups.length)
    expect(withGroups).toBeDefined()
    expect('field_states' in withGroups).toBe(false)
  })

  it('后端无 detail 块时保持原样（生产现状）', () => {
    const sections = build(baseMeta())
    const withGroups = sections.find(s => Array.isArray(s.fieldGroups) && s.fieldGroups.length)
    expect(withGroups).toBeDefined()
    expect('field_states' in withGroups).toBe(false)
  })
})
