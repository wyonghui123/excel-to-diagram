/**
 * piiField - PII 字段判定单测（B2 §5.3）
 *
 * 契约：只有后端确实掩码（声明 `semantics.pii.mask`）的字段才需要揭示入口；
 * 未声明 pii 的字段不得产生任何新行为（返回 null / false / 空串）。
 */
import { describe, it, expect } from 'vitest'
import { getPiiRule, isMaskedPiiField, resolveRevealPermission } from '@/utils/piiField'

const phoneField = {
  id: 'phone',
  semantics: { pii: { level: 'L3', mask: 'last4', reveal_permission: 'candidate:sensitive_read' } }
}

describe('piiField / getPiiRule', () => {
  it('字段定义：从 semantics.pii 取规则', () => {
    expect(getPiiRule(phoneField)).toEqual({
      level: 'L3', mask: 'last4', reveal_permission: 'candidate:sensitive_read'
    })
  })

  it('列表列：兼容已透传的 col.pii', () => {
    expect(getPiiRule({ prop: 'phone', pii: { mask: 'last4' } })).toEqual({ mask: 'last4' })
  })

  it('未声明 / 非法载体返回 null', () => {
    expect(getPiiRule(null)).toBeNull()
    expect(getPiiRule({ id: 'name', semantics: {} })).toBeNull()
    expect(getPiiRule({ id: 'x', semantics: { pii: 'last4' } })).toBeNull()
  })
})

describe('piiField / isMaskedPiiField', () => {
  it('声明 mask 才算掩码字段', () => {
    expect(isMaskedPiiField(phoneField)).toBe(true)
    expect(isMaskedPiiField({ id: 'email', semantics: { pii: { mask: 'redacted' } } })).toBe(true)
  })

  it('仅声明 level / 权限（无 mask）不算掩码字段', () => {
    expect(isMaskedPiiField({ id: 'x', semantics: { pii: { level: 'L4' } } })).toBe(false)
    expect(isMaskedPiiField({ id: 'x' })).toBe(false)
  })
})

describe('piiField / resolveRevealPermission', () => {
  it('字段级优先', () => {
    expect(resolveRevealPermission(phoneField, { semantics: { pii: { reveal_permission: 'obj:perm' } } }))
      .toBe('candidate:sensitive_read')
  })

  it('回落对象级声明', () => {
    const field = { id: 'name', semantics: { pii: { mask: 'name' } } }
    expect(resolveRevealPermission(field, { semantics: { pii: { reveal_permission: 'candidate:sensitive_read' } } }))
      .toBe('candidate:sensitive_read')
  })

  it('都未声明返回空串（不展示揭示入口）', () => {
    expect(resolveRevealPermission({ id: 'name' })).toBe('')
    expect(resolveRevealPermission(null)).toBe('')
  })
})
