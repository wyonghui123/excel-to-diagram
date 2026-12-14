/**
 * variantAccess.spec.js - 前端角色→变体解析（N3c）
 *
 * 与后端 resolve_variant_by_role 同规则；未声明 / 无命中一律返回 null（请求链路不变）。
 */
import { describe, it, expect } from 'vitest'
import {
  normalizeRoles,
  pickVariantName,
  resolveVariantByRole,
} from '@/utils/variantAccess'

describe('normalizeRoles', () => {
  it('兼容字符串与 {name} 形态，去空、转小写', () => {
    expect(normalizeRoles(['Sales', { name: 'ADMIN' }, '', null, { name: '' }]))
      .toEqual(['sales', 'admin'])
    expect(normalizeRoles(null)).toEqual([])
    expect(normalizeRoles(undefined)).toEqual([])
  })
})

describe('resolveVariantByRole', () => {
  const access = {
    sales_view: { roles: ['sales'], priority: 5 },
    finance_view: { roles: ['finance', 'admin'], priority: 10 },
    common_view: { roles: [], priority: 0 },
  }

  it('roles 为空时任意角色命中', () => {
    expect(resolveVariantByRole({ common_view: { roles: [] } }, ['guest'])).toBe('common_view')
    expect(resolveVariantByRole({ common_view: {} }, [])).toBe('common_view')
  })

  it('按角色交集命中', () => {
    expect(resolveVariantByRole(access, ['sales'])).toBe('sales_view')
    expect(resolveVariantByRole(access, [{ name: 'FINANCE' }])).toBe('finance_view')
  })

  it('priority 大者优先，同值取声明顺序在前者', () => {
    expect(resolveVariantByRole(access, ['sales', 'admin'])).toBe('finance_view')
    const tie = { a: { roles: ['x'], priority: 1 }, b: { roles: ['x'], priority: 1 } }
    expect(resolveVariantByRole(tie, ['x'])).toBe('a')
  })

  it('无命中 / 非法入参返回 null', () => {
    expect(resolveVariantByRole({ sales_view: { roles: ['sales'] } }, ['guest'])).toBeNull()
    expect(resolveVariantByRole(null, ['sales'])).toBeNull()
    expect(resolveVariantByRole({ broken: 'not-a-dict' }, ['sales'])).toBeNull()
  })
})

describe('pickVariantName', () => {
  it('未声明索引 / 角色读取失败返回 null', () => {
    expect(pickVariantName({}, () => ['admin'])).toBeNull()
    expect(pickVariantName({ meta: {} }, () => ['admin'])).toBeNull()
    expect(pickVariantName({ meta: { variant_access: {} } }, () => ['admin'])).toBeNull()
    expect(pickVariantName(
      { meta: { variant_access: { a: { roles: ['admin'] } } } },
      () => { throw new Error('no pinia') },
    )).toBeNull()
  })

  it('命中时返回变体名', () => {
    const uiMeta = { meta: { variant_access: { finance_view: { roles: ['finance'], priority: 1 } } } }
    expect(pickVariantName(uiMeta, () => ['finance'])).toBe('finance_view')
    expect(pickVariantName(uiMeta, () => [])).toBeNull()
  })
})
