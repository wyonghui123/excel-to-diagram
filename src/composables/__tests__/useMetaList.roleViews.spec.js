/**
 * useMetaList.roleViews.spec.js - N3c-2 角色视图（composable 侧）
 *
 * 覆盖：
 *   - `roleViews` 只从 ui-meta 的 `meta.variant_access` 派生，未声明 ⇒ []；
 *   - `setViewName` 切换视图时用 `?view=<名>` 重载元数据，同名切换不重复请求；
 *   - 零回归：声明了 variant_access 但当前角色未命中时，首屏仍只有 1 次 ui-meta 请求。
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

import { useMetaList } from '@/composables/useMetaList'
import { boService } from '@/services/meta/boService'
import { metaService } from '@/services/meta/metaService'

function viewConfig() {
  return {
    success: true,
    data: {
      list: {
        columns: [
          { key: 'id', label: 'ID' },
          { key: 'code', label: '编码' }
        ],
        actions: [],
        filters: []
      },
      fields: []
    }
  }
}

/** ui-meta 返回数据对象本身（非 {success,data} 包裹） */
function uiMeta(variantAccess, effectiveView) {
  const meta = { schema_version: 1, label: '演示对象' }
  if (variantAccess) meta.variant_access = variantAccess
  if (effectiveView) meta.effective_view = effectiveView
  return {
    object_type: 'demo_object',
    schema_version: 1,
    label: '演示对象',
    meta,
    list: viewConfig().data.list,
    detail: { sections: [], tabs: [] },
    form: { fields: [], tabs: [] },
    filters: [],
    field_policies: {},
    actions: []
  }
}

async function initWithUiMeta(variantAccess, effectiveView, options = {}) {
  metaService.getUiMeta.mockResolvedValue(uiMeta(variantAccess, effectiveView))
  metaService.getViewConfig.mockResolvedValue(viewConfig())
  boService.query.mockResolvedValue({ success: true, data: { items: [], total: 0 } })
  boService.evaluateActions.mockResolvedValue({ success: true, data: {} })

  const meta = useMetaList('demo_object', options)
  await meta.init()
  await flushPromises()
  await flushPromises()
  return meta
}

const ACCESS = {
  ops_triage: { roles: ['admin'], priority: 10 }
}

describe('useMetaList 角色视图索引（N3c-2）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    vi.spyOn(console, 'error').mockImplementation(() => {})
  })

  it('未声明 variant_access 时 roleViews 为空数组', async () => {
    const meta = await initWithUiMeta(null)
    expect(meta.roleViews.value).toEqual([])
  })

  it('声明 variant_access 时 roleViews 原样透出 {name, roles, priority}', async () => {
    const meta = await initWithUiMeta(ACCESS)
    expect(meta.roleViews.value).toEqual([
      { name: 'ops_triage', roles: ['admin'], priority: 10 }
    ])
  })

  it('零回归：角色未命中时不额外发 ?view= 请求', async () => {
    await initWithUiMeta(ACCESS)
    // 测试环境无 pinia 上下文 ⇒ 角色为空 ⇒ 不命中 admin ⇒ 只有首屏 1 次 ui-meta
    expect(metaService.getUiMeta).toHaveBeenCalledTimes(1)
    expect(metaService.getUiMeta).toHaveBeenCalledWith('demo_object', { view: null })
  })

  it('setViewName 切换视图：带 ?view= 重载元数据，且 roleViews 保持可用', async () => {
    const meta = await initWithUiMeta(ACCESS)
    metaService.getUiMeta.mockClear()

    const changed = await meta.setViewName('ops_triage')

    expect(changed).toBe(true)
    expect(meta.viewName.value).toBe('ops_triage')
    expect(metaService.getUiMeta).toHaveBeenCalledTimes(1)
    expect(metaService.getUiMeta).toHaveBeenCalledWith('demo_object', { view: 'ops_triage' })
    // 切换后下拉仍要有选项（响应里照旧带 meta.variant_access）
    expect(meta.roleViews.value).toEqual([
      { name: 'ops_triage', roles: ['admin'], priority: 10 }
    ])
  })

  it('同名切换不重载元数据', async () => {
    const meta = await initWithUiMeta(ACCESS)
    await meta.setViewName('ops_triage')
    metaService.getUiMeta.mockClear()

    const changed = await meta.setViewName('ops_triage')

    expect(changed).toBe(false)
    expect(metaService.getUiMeta).not.toHaveBeenCalled()
  })

  it('切回基础视图（null）会用 view=null 重载', async () => {
    const meta = await initWithUiMeta(ACCESS)
    await meta.setViewName('ops_triage')
    metaService.getUiMeta.mockClear()

    const changed = await meta.setViewName(null)

    expect(changed).toBe(true)
    expect(meta.viewName.value).toBe(null)
    expect(metaService.getUiMeta).toHaveBeenCalledWith('demo_object', { view: null })
  })
})

describe('useMetaList 深链视图（N3c-3）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    vi.spyOn(console, 'error').mockImplementation(() => {})
  })

  it('显式 viewName 首屏直接带 ?view=，不再走角色默认', async () => {
    const meta = await initWithUiMeta(ACCESS, 'ops_triage', { viewName: 'ops_triage' })

    expect(metaService.getUiMeta).toHaveBeenCalledTimes(1)
    expect(metaService.getUiMeta).toHaveBeenCalledWith('demo_object', { view: 'ops_triage' })
    expect(meta.viewName.value).toBe('ops_triage')
  })

  it('失效深链：后端回落 default 时 viewName 校正为空（状态与数据一致）', async () => {
    const meta = await initWithUiMeta(ACCESS, 'default', { viewName: 'not_exist' })

    expect(meta.viewName.value).toBe(null)
  })

  it('无 viewName 时即使 effective_view=default 也不改动（零回归）', async () => {
    const meta = await initWithUiMeta(ACCESS, 'default')

    expect(meta.viewName.value).toBe(null)
    expect(metaService.getUiMeta).toHaveBeenCalledTimes(1)
  })
})
