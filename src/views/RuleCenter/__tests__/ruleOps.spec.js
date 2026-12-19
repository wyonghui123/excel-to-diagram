import { describe, it, expect } from 'vitest'
import {
  decisionTableCodeOf,
  formatOpsResult,
  parseOpsJson,
  summarizeOpsError,
} from '../ruleOps'

describe('decisionTableCodeOf', () => {
  it('从 rule_key 或 detail/code 提取决策表 code', () => {
    expect(decisionTableCodeOf({ rule_key: 'decision_table:expense_limit' }))
      .toBe('expense_limit')
    expect(decisionTableCodeOf({ detail: { code: 'detail_code' } }))
      .toBe('detail_code')
    expect(decisionTableCodeOf({ rule_key: 'control_parameter:x' })).toBe('')
  })
})

describe('parseOpsJson', () => {
  it('解析对象 / 空值返回空对象 / 拒绝非对象与非法 JSON', () => {
    expect(parseOpsJson('{"amount": 1200}')).toEqual({ amount: 1200 })
    expect(parseOpsJson('  ')).toEqual({})
    expect(() => parseOpsJson('[1,2]', 'record')).toThrow('record:')
    expect(() => parseOpsJson('{bad', 'record')).toThrow('record:')
  })
})

describe('formatOpsResult / summarizeOpsError', () => {
  it('结果格式化与错误摘要兼容响应契约', () => {
    expect(formatOpsResult({ ok: true })).toContain('"ok": true')
    expect(formatOpsResult('text')).toBe('text')
    expect(summarizeOpsError({ message: '导入失败' }, 'fallback')).toBe('导入失败')
    expect(summarizeOpsError({}, 'fallback')).toBe('fallback')
  })
})
