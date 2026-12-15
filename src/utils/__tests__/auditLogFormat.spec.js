import { describe, it, expect, afterEach } from 'vitest'
import { getObjectTypeLabel } from '../auditLogFormat'
import { objectTypeService } from '@/services/meta/objectTypeService'

describe('auditLogFormat.getObjectTypeLabel（P1-E SSOT 接线）', () => {
  afterEach(() => {
    objectTypeService.labels = {}
  })

  it('行级注入 object_type_label 最优先', () => {
    objectTypeService.labels = { purchase_order: '采购订单' }
    expect(getObjectTypeLabel('purchase_order', { object_type_label: '采购订单（后端注入）' }))
      .toBe('采购订单（后端注入）')
  })

  it('本地别名表文案保持不变（含历史别名与伪类型）', () => {
    // 注册表里可能有不同叫法，但审计界面文案钉死，避免改名导致审计文案漂移
    objectTypeService.labels = {
      role: '权限集',
      sub_domain: '子领域',
      __audit_failure__: '审计失败'
    }
    expect(getObjectTypeLabel('role')).toBe('权限集（历史）')
    expect(getObjectTypeLabel('user_group')).toBe('组织（历史）')
    // sub_domain 于 2026-12-14 统一为「子领域」（与 /meta/objects 下发的 label 一致）
    expect(getObjectTypeLabel('sub_domain')).toBe('子领域')
    expect(getObjectTypeLabel('__audit_failure__')).toBe('审计异常')
    expect(getObjectTypeLabel('product')).toBe('产品')
  })

  it('本地表未登记的 BO 读后端注册表 /meta/objects', () => {
    objectTypeService.labels = { purchase_order: '采购订单', invoice: '发票' }
    expect(getObjectTypeLabel('purchase_order')).toBe('采购订单')
    expect(getObjectTypeLabel('invoice')).toBe('发票')
  })

  it('注册表未加载或未命中时回落原值', () => {
    objectTypeService.labels = {}
    expect(getObjectTypeLabel('some_unknown_bo')).toBe('some_unknown_bo')
  })

  it('空 type 返回空串', () => {
    expect(getObjectTypeLabel('')).toBe('')
    expect(getObjectTypeLabel(null)).toBe('')
    expect(getObjectTypeLabel(undefined)).toBe('')
  })

  it('log 对象缺少 label 字段时不误用原值', () => {
    objectTypeService.labels = { menu: '菜单' }
    expect(getObjectTypeLabel('menu', {})).toBe('菜单')
    expect(getObjectTypeLabel('menu', { object_type_label: '' })).toBe('菜单')
  })
})
