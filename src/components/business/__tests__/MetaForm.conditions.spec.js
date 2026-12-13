/**
 * [13.10 B1 2026-12-13] MetaForm 字段级条件消费单测
 *
 * 零回归断言：未声明 visible_when / required_when 的字段，渲染与必填标记
 * 与接线前逐字一致；只有声明且条件命中时才隐藏 / 变必填。
 */
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import MetaForm from '@/components/business/MetaForm.vue'
import { evalAnyCondition } from '@/utils/conditionDict'

const FIELDS = [
  { key: 'mode', label: '模式', type: 'text' },
  { key: 'extra', label: '额外字段', type: 'text', visible_when: "mode == 'manual'" },
  { key: 'note', label: '备注', type: 'text', required_when: { field: 'mode', equals: 'manual' } },
  { key: 'plain', label: '普通字段', type: 'text' }
]

const mountWith = (modelValue) => mount(MetaForm, { props: { fields: FIELDS, modelValue } })

describe('MetaForm / 字段级条件', () => {
  it('条件未命中：隐藏 visible_when 字段、不标记 required_when 字段', () => {
    const wrapper = mountWith({ mode: 'auto' })
    expect(wrapper.text()).toContain('普通字段')
    expect(wrapper.text()).not.toContain('额外字段')
    expect(wrapper.findAll('.mf-required')).toHaveLength(0)
  })

  it('条件命中：显示字段且自动变为必填', () => {
    const wrapper = mountWith({ mode: 'manual' })
    expect(wrapper.text()).toContain('额外字段')
    expect(wrapper.findAll('.mf-required')).toHaveLength(1)
  })

  it('未声明条件的字段始终渲染（原行为）', () => {
    const wrapper = mountWith({})
    expect(wrapper.text()).toContain('普通字段')
    expect(wrapper.findAll('.mf-required')).toHaveLength(0)
  })
})

describe('conditionDict / evalAnyCondition 双形态', () => {
  it('字符串表达式走 safeExpression', () => {
    expect(evalAnyCondition("mode == 'manual'", { mode: 'manual' })).toBe(true)
    expect(evalAnyCondition("mode == 'manual'", { mode: 'auto' })).toBe(false)
    expect(evalAnyCondition("mode == 'manual' and qty > 0", { mode: 'manual', qty: 3 })).toBe(true)
  })

  it('dict 走封闭文法，缺省/非法 fail-open', () => {
    expect(evalAnyCondition({ field: 'mode', equals: 'manual' }, { mode: 'manual' })).toBe(true)
    expect(evalAnyCondition(null, {})).toBe(true)
    expect(evalAnyCondition(undefined, {})).toBe(true)
  })
})