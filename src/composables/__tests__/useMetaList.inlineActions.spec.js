/**
 * useMetaList.inlineActions.spec.js - B3 列表内联 available_actions 消费
 *
 * 验证：
 * 1. 列表响应带 available_actions → 不再请求 actions/evaluate
 * 2. 响应不带字段（旧后端）→ 仍调用一次 actions/evaluate
 * 3. 字段存在但某动作无 verdict → 回退本地规则（缺失 ≠ 拒绝）
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { flushPromises } from '@vue/test-utils'

vi.mock('@/services/meta/boService', () => {
  const boService = {
    query: vi.fn(),
    evaluateActions: vi.fn(),
    _clearCache: vi.fn(),
    clearCache: vi.fn()
  }
  return { boService, default: boService }
})

vi.mock('@/services/meta/metaService', () => {
  const metaService = {
    getViewConfig: vi.fn(),
    getUiMeta: vi.fn(),
    clearCache: vi.fn()
  }
  return { metaService, default: metaService }
})

// 本地兜底可用（证明「无 verdict」时走的是本地规则而不是一律拒绝）
vi.mock('@/services/domain/P02/permissionService', () => ({ can: vi.fn(() => true) }))
vi.mock('@/stores/authStore', () => ({
  useAuthStore: () => ({ hasPermission: () => true })
}))

import { useMetaList } from '@/composables/useMetaList'
import { boService } from '@/services/meta/boService'
import { metaService } from '@/services/meta/metaService'

function uiMeta() {
  return {
    schema_version: 1,
    object_type: 'demo_object',
    label: '演示对象',
    list: {
      columns: [{ key: 'id', label: 'ID' }],
      actions: [
        { id: 'submit', position: 'row', permission: 'crud_submit' },
        { id: 'delete', position: 'row', permission: 'crud_delete' }
      ],
      filters: []
    },
    detail: { sections: [], tabs: [] },
    form: { fields: [], tabs: [] },
    filters: [],
    field_policies: {},
    actions: []
  }
}

async function initWithItems(items) {
  metaService.getUiMeta.mockResolvedValue(uiMeta())
  metaService.getViewConfig.mockResolvedValue({ success: true, data: uiMeta().list })
  boService.query.mockResolvedValue({ success: true, data: { items, total: items.length } })
  boService.evaluateActions.mockResolvedValue({ success: true, data: {} })

  const meta = useMetaList('demo_object', {})
  await meta.init()
  await flushPromises()
  await flushPromises()
  return meta
}

describe('useMetaList 列表内联 available_actions（B3）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.spyOn(console, 'error').mockImplementation(() => {})
    vi.spyOn(console, 'warn').mockImplementation(() => {})
  })

  it('行内字段存在时不再请求 actions/evaluate', async () => {
    const meta = await initWithItems([{
      id: 1,
      name: 'a',
      available_actions: {
        submit: { enabled: true, reason: '', required_permission: 'crud_submit' },
        delete: { enabled: false, reason: 'system_record', required_permission: 'crud_delete' }
      }
    }])

    expect(meta.data.value.length).toBe(1)
    expect(boService.evaluateActions).not.toHaveBeenCalled()
    expect(meta.getRowActions({ id: 1 }).map(a => a.key)).toEqual(['submit'])
  })

  it('行内字段缺失时回退 actions/evaluate', async () => {
    const meta = await initWithItems([{ id: 1, name: 'a' }])
    expect(meta.data.value.length).toBe(1)
    expect(boService.evaluateActions).toHaveBeenCalledTimes(1)
  })

  it('字段存在但动作无 verdict 时回退本地规则（不误禁用）', async () => {
    const meta = await initWithItems([{
      id: 1,
      name: 'a',
      available_actions: {
        submit: { enabled: true, reason: '', required_permission: 'crud_submit' }
      }
    }])

    expect(boService.evaluateActions).not.toHaveBeenCalled()
    // delete 无 verdict → 本地权限（本文件 mock 为允许）→ 保留
    expect(meta.getRowActions({ id: 1 }).map(a => a.key)).toEqual(['submit', 'delete'])
  })
})
