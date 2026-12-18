import { describe, it, expect, afterEach } from 'vitest'
import {
  GENERATED_OPERATOR_CATALOG,
} from '../operatorCatalog.generated'
import {
  getOperatorOptions,
  normalizeOp,
  setOperatorCatalog,
  OPERATOR_LABELS,
  OPERATOR_SYMBOLS,
} from '../operators'

afterEach(() => {
  setOperatorCatalog(GENERATED_OPERATOR_CATALOG)
})

describe('operator metadata is catalog driven', () => {
  it('baseline symbols/labels come from generated backend catalog', () => {
    expect(OPERATOR_SYMBOLS.ge).toBe('>=')
    expect(OPERATOR_LABELS.ge).toBe('大于等于')
    expect(OPERATOR_LABELS.ne).toBe('不等于')
    expect(OPERATOR_LABELS.like).toBe('模糊匹配')
    expect(normalizeOp('gte')).toBe('ge')
    expect(normalizeOp('<>')).toBe('ne')
  })

  it('runtime catalog injection updates symbols, labels and aliases', () => {
    setOperatorCatalog({
      operators: [
        {
          code: 'ge',
          symbol: '>=',
          label: '自定义大于等于',
          aliases: ['>=', 'gte'],
        },
      ],
      field_type_operators: { number: ['ge'] },
    })
    expect(OPERATOR_SYMBOLS.ge).toBe('>=')
    expect(OPERATOR_LABELS.ge).toBe('自定义大于等于')
    expect(normalizeOp('GTE')).toBe('ge')
    expect(getOperatorOptions('number')).toEqual([
      { value: '>=', label: '自定义大于等于' },
    ])
  })

  it('allowed_operators from backend drive options when provided', () => {
    const opts = getOperatorOptions('text', ['like'])
    expect(opts).toEqual([{ value: 'LIKE', label: '模糊匹配' }])
  })
})
