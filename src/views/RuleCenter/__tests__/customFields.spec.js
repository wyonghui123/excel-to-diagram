import { describe, expect, it } from 'vitest'
import {
  buildCreatePayload,
  formatReferences,
  normalizeCustomFieldItems,
  splitPreviousIds,
  summarizeCustomFieldError,
} from '@/views/RuleCenter/customFields'

describe('customFields helpers', () => {
  it('splits previous_ids and builds create payload', () => {
    expect(splitPreviousIds(' cf_a, cf_b ,, ')).toEqual(['cf_a', 'cf_b'])
    expect(buildCreatePayload({
      object_id: ' sales_order ',
      field_id: 'cf_cost',
      label: '成本',
      data_type: 'Number',
      nullable: false,
      previous_ids: 'cf_old',
    })).toEqual({
      object_id: 'sales_order',
      field_id: 'cf_cost',
      label: '成本',
      description: null,
      data_type: 'number',
      nullable: false,
      status: 'draft',
      previous_ids: ['cf_old'],
    })
  })

  it('normalizes list response and formats references', () => {
    expect(normalizeCustomFieldItems({ data: { items: [{ field_id: 'cf_a' }] } }))
      .toEqual([{ field_id: 'cf_a' }])
    expect(normalizeCustomFieldItems({})).toEqual([])
    const text = formatReferences({ data: { items: [{ code: 'AP_COST' }] } })
    expect(JSON.parse(text)).toEqual({
      total: 1,
      items: [{ code: 'AP_COST' }],
    })
  })

  it('summarizes API errors', () => {
    expect(summarizeCustomFieldError(
      { response: { data: { message: '字段已存在' } } }, 'fallback'))
      .toBe('字段已存在')
    expect(summarizeCustomFieldError({ message: '网络错误' }, 'fallback'))
      .toBe('网络错误')
    expect(summarizeCustomFieldError({}, 'fallback')).toBe('fallback')
  })
})
