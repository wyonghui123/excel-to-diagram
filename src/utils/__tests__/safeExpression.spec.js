/**
 * safeExpression.spec.js - YAML 条件表达式求值（P-5 编译缓存）
 *
 * 契约：编译缓存是纯优化，求值结果必须与历史「逐次解析」逐位一致；
 *       缓存在 (prefix, expr) 维度复用、有上限、可清空；错误仍 fail-closed。
 */
import { describe, it, expect, beforeEach, vi, afterEach } from 'vitest'
import {
  evaluateCondition,
  clearCompiledCache,
  getCompiledCacheSize
} from '@/utils/safeExpression'

describe('evaluateCondition - 语义', () => {
  it('常量与空值：空表达式恒真、true/false 字面量直接返回', () => {
    expect(evaluateCondition('', {})).toBe(true)
    expect(evaluateCondition(null, {})).toBe(true)
    expect(evaluateCondition(123, {})).toBe(true)
    expect(evaluateCondition('true', {})).toBe(true)
    expect(evaluateCondition('false', {})).toBe(false)
    expect(evaluateCondition(' row.is_current !== true ', { is_current: true })).toBe(false)
  })

  it('非对象记录 fail-closed', () => {
    expect(evaluateCondition('row.status === 1', null)).toBe(false)
    expect(evaluateCondition('row.status === 1', 'text')).toBe(false)
  })

  it('比较 / 取反 / in 列表 / and or 优先级', () => {
    expect(evaluateCondition("row.status === 'draft'", { status: 'draft' })).toBe(true)
    expect(evaluateCondition("row.status !== 'approved'", { status: 'draft' })).toBe(true)
    expect(evaluateCondition('row.amount > 100', { amount: 101 })).toBe(true)
    expect(evaluateCondition('!row.enabled', { enabled: false })).toBe(true)
    expect(evaluateCondition("row.status in ['planned', 'confirmed']", { status: 'confirmed' })).toBe(true)
    expect(evaluateCondition("row.status in ['planned']", { status: 'draft' })).toBe(false)
    // or 先拆：a and b or c，c 为真即整体为真
    expect(evaluateCondition('row.a and row.b or row.c', { a: false, b: false, c: true })).toBe(true)
    expect(evaluateCondition('row.a and row.b', { a: true, b: false })).toBe(false)
  })

  it('自定义 prefix 与 record./self. 前缀等价', () => {
    expect(evaluateCondition('record.status === 1', { status: 1 })).toBe(true)
    expect(evaluateCondition('self.status === 1', { status: 1 })).toBe(true)
    expect(evaluateCondition('item.status === 1', { status: 1 }, 'item')).toBe(true)
  })

  it('禁止访问原型链：fail-closed 并记录错误', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(evaluateCondition('row.__proto__ === 1', { a: 1 })).toBe(false)
    expect(spy).toHaveBeenCalled()
    spy.mockRestore()
  })
})

describe('编译缓存 - 复用与上限', () => {
  beforeEach(() => clearCompiledCache())
  afterEach(() => clearCompiledCache())

  it('同一表达式多次求值只编译一次，结果稳定', () => {
    const record = { status: 'draft' }
    for (let i = 0; i < 50; i++) {
      expect(evaluateCondition("row.status === 'draft'", record)).toBe(true)
    }
    expect(getCompiledCacheSize()).toBe(1)
  })

  it('prefix 不同视为不同条目', () => {
    evaluateCondition('a.status === 1', { status: 1 })
    evaluateCondition('a.status === 1', { status: 1 }, 'a')
    expect(getCompiledCacheSize()).toBe(2)
  })

  it('缓存条目数不超过上限', () => {
    for (let i = 0; i < 620; i++) {
      evaluateCondition(`row.f${i} === ${i}`, { [`f${i}`]: i })
    }
    expect(getCompiledCacheSize()).toBeLessThanOrEqual(500)
  })

  it('命中缓存后结果与首次一致（表达式不可变）', () => {
    const expr = "row.type in ['a', 'b'] and row.ok === true"
    expect(evaluateCondition(expr, { type: 'b', ok: true })).toBe(true)
    expect(evaluateCondition(expr, { type: 'c', ok: true })).toBe(false)
    expect(evaluateCondition(expr, { type: 'a', ok: false })).toBe(false)
  })
})
