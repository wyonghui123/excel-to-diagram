/**
 * FieldGroupSection.conditions.spec.js - 详情侧字段条件消费（13.10 B5）
 *
 * 契约：只认 section.field_states[fieldId].visible_when；
 * 未声明 ⇒ 渲染与旧版逐字一致（不过滤）；声明 ⇒ 条件为假的字段不渲染；
 * 整组字段全隐藏 ⇒ 省略该卡片；详情只读，readonly / required 不处理。
 */
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'
import FieldGroupSection from '../FieldGroupSection.vue'

const stubs = {
  AppCard: {
    template: '<div class="card"><slot name="header" /><slot /></div>'
  },
  AppIcon: true,
  'el-tag': { template: '<span><slot /></span>' },
  ObjectPageField: {
    props: ['fieldKey'],
    template: '<span class="field">{{ fieldKey }}</span>'
  }
}

function mountSection({ fieldGroups, field_states, formData }) {
  return mount(FieldGroupSection, {
    props: {
      section: { key: 'main', fieldGroups, ...(field_states ? { field_states } : {}) },
      formData,
      fieldDefs: {}
    },
    global: { stubs }
  })
}

function renderedFields(wrapper) {
  return wrapper.findAll('.field').map(node => node.text())
}

describe('FieldGroupSection 字段条件', () => {
  it('未声明 field_states 时渲染全部字段', () => {
    const wrapper = mountSection({
      fieldGroups: [
        { title: '基本信息', fields: ['status', 'code'] },
        { title: '扩展', fields: ['extra'] }
      ],
      formData: { status: 'draft', code: 'C1' }
    })
    expect(renderedFields(wrapper)).toEqual(['status', 'code', 'extra'])
    expect(wrapper.findAll('.card')).toHaveLength(2)
  })

  it('封闭文法 visible_when 为假时隐藏字段，为真时保留', () => {
    const wrapper = mountSection({
      fieldGroups: [{ title: '基本信息', fields: ['status', 'reason'] }],
      field_states: {
        reason: { visible_when: { field: 'status', in: ['rejected', 'cancelled'] } }
      },
      formData: { status: 'draft' }
    })
    expect(renderedFields(wrapper)).toEqual(['status'])

    const wrapper2 = mountSection({
      fieldGroups: [{ title: '基本信息', fields: ['status', 'reason'] }],
      field_states: {
        reason: { visible_when: { field: 'status', in: ['rejected', 'cancelled'] } }
      },
      formData: { status: 'rejected' }
    })
    expect(renderedFields(wrapper2)).toEqual(['status', 'reason'])
  })

  it('legacy 字符串表达式同样生效', () => {
    const wrapper = mountSection({
      fieldGroups: [{ title: '基本信息', fields: ['status', 'approved_at'] }],
      field_states: {
        approved_at: { visible_when: "status == 'approved'" }
      },
      formData: { status: 'approved' }
    })
    expect(renderedFields(wrapper)).toEqual(['status', 'approved_at'])
  })

  it('整组字段全隐藏时省略该卡片', () => {
    const wrapper = mountSection({
      fieldGroups: [
        { title: '基本信息', fields: ['status'] },
        { title: '审批信息', fields: ['approver', 'approved_at'] }
      ],
      field_states: {
        approver: { visible_when: { field: 'status', equals: 'approved' } },
        approved_at: { visible_when: { field: 'status', equals: 'approved' } }
      },
      formData: { status: 'draft' }
    })
    expect(wrapper.findAll('.card')).toHaveLength(1)
    expect(renderedFields(wrapper)).toEqual(['status'])
  })

  it('未知条件形态 fail-open（字段保留），不因错误声明隐藏数据', () => {
    const wrapper = mountSection({
      fieldGroups: [{ title: '基本信息', fields: ['status', 'legacy'] }],
      field_states: { legacy: { visible_when: { unknown: true } } },
      formData: { status: 'draft' }
    })
    expect(renderedFields(wrapper)).toEqual(['status', 'legacy'])
  })

  it('条件随 formData 变化实时重算', async () => {
    const formData = reactive({ status: 'draft' })
    const wrapper = mountSection({
      fieldGroups: [{ title: '基本信息', fields: ['status', 'reason'] }],
      field_states: { reason: { visible_when: { field: 'status', equals: 'rejected' } } },
      formData
    })
    expect(renderedFields(wrapper)).toEqual(['status'])

    formData.status = 'rejected'
    await nextTick()
    expect(renderedFields(wrapper)).toEqual(['status', 'reason'])
  })
})