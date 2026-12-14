/**
 * [F13-5b-1 2026-12-14] MetaForm 为承接 payload_schema 补的两项能力：
 *   · date → 原生 date 输入（此前无 date 分支，会渲染成空）
 *   · maxlength → 文本/多行输入的长度约束（此前 max_length 静默丢失）
 * 只断言新增分支，不改动既有类型的行为。
 */
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import MetaForm from '@/components/business/MetaForm.vue'

describe('MetaForm / date 与 maxlength（F13-5b-1 新增）', () => {
  it('type=date 渲染原生 date 输入并双向绑定', async () => {
    const fields = [{ key: 'start_date', label: '起始日期', type: 'date' }]
    const wrapper = mount(MetaForm, { props: { fields, modelValue: {} } })
    const input = wrapper.find('input[type="date"]')
    expect(input.exists()).toBe(true)
    await input.setValue('2026-12-14')
    const emitted = wrapper.emitted('update:modelValue')
    expect(emitted).toBeTruthy()
    expect(emitted.at(-1)[0]).toMatchObject({ start_date: '2026-12-14' })
  })

  it('text 字段的 maxlength 落到 input 属性', () => {
    const fields = [{ key: 'recipient', label: '接收单位', type: 'text', maxlength: 128 }]
    const wrapper = mount(MetaForm, { props: { fields, modelValue: {} } })
    expect(wrapper.find('input.mf-input').attributes('maxlength')).toBe('128')
  })

  it('textarea 的 maxlength 落到 textarea 属性', () => {
    const fields = [{ key: 'reason', label: '说明', type: 'textarea', maxlength: 500 }]
    const wrapper = mount(MetaForm, { props: { fields, modelValue: {} } })
    const textarea = wrapper.find('textarea.mf-textarea')
    expect(textarea.exists()).toBe(true)
    expect(textarea.attributes('maxlength')).toBe('500')
  })

  it('未声明 maxlength 的字段不带该属性（零回归）', () => {
    const fields = [{ key: 'note', label: '备注', type: 'text' }]
    const wrapper = mount(MetaForm, { props: { fields, modelValue: {} } })
    expect(wrapper.find('input.mf-input').attributes('maxlength')).toBeUndefined()
  })

  it('date 字段的 required 会渲染必填标记', () => {
    const fields = [{ key: 'd', label: '日期', type: 'date', required: true }]
    const wrapper = mount(MetaForm, { props: { fields, modelValue: {} } })
    expect(wrapper.findAll('.mf-required')).toHaveLength(1)
  })
})
