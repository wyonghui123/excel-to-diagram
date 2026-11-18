import { describe, it, expect } from 'vitest'
import { normalizeValidationErrors } from '../validationErrors'

const emptyGrouped = () => ({ E: [], W: [], I: [], S: [] })

describe('normalizeValidationErrors', () => {
  it('按 field_id 归集字段文案并去重', () => {
    const result = {
      success: false,
      errors: [
        { field_id: 'code', field_name: '编码', rule: 'required', message: '编码 不能为空' },
        { field_id: 'code', field_name: '编码', rule: 'required', message: '编码 不能为空' },
        { field_id: 'qty', field_name: '数量', rule: 'numeric_min', message: '数量 不能小于 1' }
      ]
    }

    const { fieldErrors, messages } = normalizeValidationErrors(result)

    expect(fieldErrors).toEqual({
      code: '编码 不能为空',
      qty: '数量 不能小于 1'
    })
    expect(messages).toEqual(['编码 不能为空', '数量 不能小于 1'])
  })

  it('优先读 messages[] 并按 E/W/I 分组', () => {
    const result = {
      success: false,
      messages: [
        {
          message_code: 'VAL-0001', message_type: 'E', text: '编码 为必填项', field_id: 'code'
        },
        {
          message_code: 'RUL-0101', message_type: 'W', text: '存在风险，是否继续？', field_id: 'code'
        },
        {
          message_code: 'IMP-0201', message_type: 'I', text: '已跳过 3 行空白数据', field_id: ''
        }
      ],
      errors: [{ field_id: 'ignored', message: '不应被使用' }]
    }

    const { fieldErrors, messages, grouped } = normalizeValidationErrors(result)

    expect(grouped).toEqual({
      E: ['编码 为必填项'],
      W: ['存在风险，是否继续？'],
      I: ['已跳过 3 行空白数据'],
      S: []
    })
    expect(messages).toEqual(['编码 为必填项', '存在风险，是否继续？', '已跳过 3 行空白数据'])
    // 只有 E 参与字段高亮
    expect(fieldErrors).toEqual({ code: '编码 为必填项' })
  })

  it('messages[] 为空时回退 errors[] / details[]', () => {
    const fallback = {
      messages: [],
      errors: [{ field_id: 'name', message: '名称 不能为空', message_type: 'E' }]
    }
    expect(normalizeValidationErrors(fallback).grouped.E).toEqual(['名称 不能为空'])

    const legacy = {
      details: [{ field_name: 'currency_id', rule: 'required', message: '币种 不能为空' }]
    }
    const { fieldErrors, grouped } = normalizeValidationErrors(legacy)
    expect(fieldErrors.currency_id).toBe('币种 不能为空')
    expect(grouped.E).toEqual(['币种 不能为空'])
  })

  it('errors 优先于 details，空结果返回空结构', () => {
    expect(normalizeValidationErrors(null)).toEqual({
      fieldErrors: {}, messages: [], grouped: emptyGrouped()
    })
    expect(normalizeValidationErrors({ errors: [] })).toEqual({
      fieldErrors: {}, messages: [], grouped: emptyGrouped()
    })

    const result = {
      errors: [{ field_id: 'name', message: '名称 不能为空' }],
      details: [{ field_id: 'other', message: '不应被使用' }]
    }
    const { fieldErrors } = normalizeValidationErrors(result)
    expect(fieldErrors).toEqual({ name: '名称 不能为空' })
  })

  it('忽略无消息项与非对象项', () => {
    const result = {
      errors: [null, 'bad', { field_id: 'x' }, { field_id: 'y', message: '错误' }]
    }
    const { fieldErrors, messages } = normalizeValidationErrors(result)
    expect(fieldErrors).toEqual({ y: '错误' })
    expect(messages).toEqual(['错误'])
  })
})
