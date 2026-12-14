/**
 * PiiRevealValue - 敏感字段展示单测（B2 §5.3）
 *
 * 契约：掩码值原样展示；揭示入口只在「字段声明 pii.mask + 用户具备权限码 + 记录已保存」时出现。
 */
import { describe, it, expect, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { useAuthStore } from '@/stores/authStore'
import PiiRevealValue from '@/components/business/PiiReveal/PiiRevealValue.vue'

const MASKED_FIELD = {
  id: 'phone',
  semantics: { pii: { level: 'L3', mask: 'last4', reveal_permission: 'candidate:sensitive_read' } }
}

function mountValue(props = {}) {
  return mount(PiiRevealValue, {
    props: {
      objectType: 'candidate',
      recordId: 7,
      fieldKey: 'phone',
      field: MASKED_FIELD,
      label: '手机号',
      value: '*******8000',
      ...props
    }
  })
}

function setPermissions(permissions) {
  const store = useAuthStore()
  store.user = { user_id: 1, username: 'tester', permissions }
}

describe('PiiRevealValue', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('默认展示后端掩码值，不自行脱敏', () => {
    setPermissions([])
    const wrapper = mountValue()
    expect(wrapper.find('.pii-value__text').text()).toBe('*******8000')
  })

  it('无权限码时不给揭示入口', () => {
    setPermissions(['candidate:read'])
    const wrapper = mountValue()
    expect(wrapper.find('.pii-value__toggle').exists()).toBe(false)
  })

  it('有权限码时给揭示入口', () => {
    setPermissions(['candidate:sensitive_read'])
    const wrapper = mountValue()
    expect(wrapper.find('.pii-value__toggle').exists()).toBe(true)
  })

  it('未声明 pii.mask 的字段走纯文本（无按钮）', () => {
    setPermissions(['candidate:sensitive_read'])
    const wrapper = mountValue({ field: { id: 'name' }, value: '张三' })
    expect(wrapper.find('.pii-value__toggle').exists()).toBe(false)
    expect(wrapper.find('.pii-value__text').text()).toBe('张三')
  })

  it('空值展示为 -', () => {
    setPermissions(['candidate:sensitive_read'])
    const wrapper = mountValue({ value: '' })
    expect(wrapper.find('.pii-value__text').text()).toBe('-')
  })
})
