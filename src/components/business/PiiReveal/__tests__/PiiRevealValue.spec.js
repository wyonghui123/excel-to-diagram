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
import MetaListTableCell from '@/components/business/MetaListPage/MetaListTableCell.vue'
import ObjectPageField from '@/components/business/ObjectPage/ObjectPageField.vue'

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

  // ── [D14-11 2026-12-15] 对象级 reveal_permission 回落 ──
  const FIELD_ONLY_MASK = {
    id: 'full_name',
    semantics: { pii: { level: 'L3', mask: 'name' } }
  }
  const OBJECT_META = {
    semantics: { pii: { reveal_permission: 'candidate:sensitive_read' } }
  }

  it('字段仅声明 mask、权限码在对象层：传 objectMeta 且有权限 → 揭示入口出现', () => {
    setPermissions(['candidate:sensitive_read'])
    const wrapper = mountValue({
      field: FIELD_ONLY_MASK,
      fieldKey: 'full_name',
      objectMeta: OBJECT_META
    })
    expect(wrapper.find('.pii-value__toggle').exists()).toBe(true)
  })

  it('对象级权限但用户无权限码 → 不给揭示入口', () => {
    setPermissions(['candidate:read'])
    const wrapper = mountValue({
      field: FIELD_ONLY_MASK,
      fieldKey: 'full_name',
      objectMeta: OBJECT_META
    })
    expect(wrapper.find('.pii-value__toggle').exists()).toBe(false)
  })

  it('未传 objectMeta 且字段无 reveal_permission → 无入口（回归护栏）', () => {
    setPermissions(['candidate:sensitive_read'])
    const wrapper = mountValue({ field: FIELD_ONLY_MASK, fieldKey: 'full_name' })
    expect(wrapper.find('.pii-value__toggle').exists()).toBe(false)
  })
})

describe('D14-11 调用点透传 objectMeta', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('MetaListTableCell 透传对象级语义使列表揭示入口生效', () => {
    setPermissions(['candidate:sensitive_read'])
    const column = {
      prop: 'full_name',
      label: '姓名',
      pii: { level: 'L3', mask: 'name' }
    }
    const wrapper = mount(MetaListTableCell, {
      props: {
        row: { id: 7, full_name: '****' },
        column,
        objectType: 'dependent',
        objectMeta: { semantics: { pii: { reveal_permission: 'candidate:sensitive_read' } } },
        isFkColumn: () => false,
        isBusinessKeyColumn: () => false,
        isBadgeColumn: () => false,
        getCellDisplayValue: () => '****'
      }
    })
    expect(wrapper.find('.pii-value__toggle').exists()).toBe(true)
  })

  it('ObjectPageField 透传 objectMeta 到 PiiRevealValue', () => {
    setPermissions(['candidate:sensitive_read'])
    const wrapper = mount(ObjectPageField, {
      props: {
        fieldKey: 'full_name',
        formData: { full_name: '****' },
        fieldDefs: {
          full_name: { label: '姓名', semantics: { pii: { level: 'L3', mask: 'name' } } }
        },
        objectType: 'dependent',
        objectId: 7,
        objectMeta: { semantics: { pii: { reveal_permission: 'candidate:sensitive_read' } } }
      }
    })
    expect(wrapper.find('.pii-value__toggle').exists()).toBe(true)
  })
})
