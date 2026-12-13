/**
 * useListViewPresets.spec.js - 列表命名视图本地预设（13.10 B3）
 *
 * 覆盖：键格式 / 存取往返与清洗 / 列表排序 / 删除 / 版本不匹配丢弃 /
 *       非法 JSON 降级 / 空 objectType 不落盘。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest'
import { ref } from 'vue'
import {
  VIEW_PRESETS_VERSION,
  buildViewPresetsKey,
  normalizeSort,
  normalizeViewPreset,
  createViewPresetStore,
  useListViewPresets,
  useViewPresetActions
} from '@/components/business/MetaListPage/useListViewPresets'

function createMemoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial))
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: (key) => map.delete(key),
    _map: map
  }
}

const OBJECT_TYPE = 'sales_order'

describe('useListViewPresets', () => {
  let storage
  let store

  beforeEach(() => {
    storage = createMemoryStorage()
    store = createViewPresetStore({ objectType: OBJECT_TYPE, storage })
  })

  it('buildViewPresetsKey 按对象类型生成，空类型返回空键', () => {
    expect(buildViewPresetsKey(OBJECT_TYPE)).toBe('meta-ui:list-views:sales_order')
    expect(buildViewPresetsKey('')).toBe('')
    expect(buildViewPresetsKey(undefined)).toBe('')
  })

  it('normalizeSort 只接受 { prop, order } 合法组合', () => {
    expect(normalizeSort({ prop: 'code', order: 'asc' })).toEqual({ prop: 'code', order: 'asc' })
    expect(normalizeSort({ prop: 'code', order: 'desc' })).toEqual({ prop: 'code', order: 'desc' })
    expect(normalizeSort({ prop: '', order: 'asc' })).toBeNull()
    expect(normalizeSort({ prop: 'code', order: 'up' })).toBeNull()
    expect(normalizeSort(null)).toBeNull()
  })

  it('normalizeViewPreset 复用偏好清洗规则并保留合法排序', () => {
    const preset = normalizeViewPreset({
      columnOrder: ['name', 'name', 1, ''],
      hidden: ['status'],
      width: { name: 160, bad: -1 },
      pageSize: 20,
      filters: { panel: { status: 'open' }, header: 'bad' },
      sort: { prop: 'name', order: 'desc' },
      unknownKey: 'ignored'
    })
    expect(preset.columnOrder).toEqual(['name'])
    expect(preset.hidden).toEqual(['status'])
    expect(preset.width).toEqual({ name: 160 })
    expect(preset.pageSize).toBe(20)
    expect(preset.filters).toEqual({ panel: { status: 'open' }, header: {} })
    expect(preset.sort).toEqual({ prop: 'name', order: 'desc' })
    expect(preset.unknownKey).toBeUndefined()
  })

  it('保存后可原样读回，列表按更新时间倒序', () => {
    store.save('我的视图', { columnOrder: ['name'], hidden: ['status'], width: { name: 180 } }, '2026-12-13T01:00:00.000Z')
    store.save('看板视图', { pageSize: 50, sort: { prop: 'code', order: 'asc' } }, '2026-12-13T02:00:00.000Z')

    const loaded = store.get('我的视图')
    expect(loaded.columnOrder).toEqual(['name'])
    expect(loaded.hidden).toEqual(['status'])
    expect(loaded.width).toEqual({ name: 180 })
    expect(loaded.pageSize).toBeNull()
    expect(loaded.sort).toBeNull()
    expect(loaded.updatedAt).toBe('2026-12-13T01:00:00.000Z')

    expect(store.list().map(item => item.name)).toEqual(['看板视图', '我的视图'])
    expect(store.get('不存在的视图')).toBeNull()
  })

  it('删除只移除目标视图，其余保留', () => {
    store.save('A', { columnOrder: ['name'] })
    store.save('B', { columnOrder: ['code'] })

    expect(store.remove('A')).toBe(true)
    expect(store.get('A')).toBeNull()
    expect(store.get('B')).not.toBeNull()
    expect(store.remove('A')).toBe(false)
  })

  it('版本不匹配整份丢弃，不抛错', () => {
    storage.setItem(buildViewPresetsKey(OBJECT_TYPE), JSON.stringify({
      version: VIEW_PRESETS_VERSION + 1,
      views: { A: { columnOrder: ['name'], updatedAt: '2026-12-13T00:00:00.000Z' } }
    }))
    expect(store.list()).toEqual([])
    expect(store.get('A')).toBeNull()
  })

  it('非法 JSON 降级为空预设，后续保存可恢复', () => {
    storage.setItem(buildViewPresetsKey(OBJECT_TYPE), '{not-json')
    expect(store.list()).toEqual([])
    expect(store.save('恢复', { columnOrder: ['name'] })).toBe(true)
    expect(store.get('恢复')).not.toBeNull()
  })

  it('空 objectType 不读不写', () => {
    const noType = createViewPresetStore({ objectType: '', storage })
    expect(noType.save('A', { columnOrder: ['name'] })).toBe(false)
    expect(noType.list()).toEqual([])
    expect(storage._map.size).toBe(0)
  })

  it('useListViewPresets 提供响应式视图名清单', () => {
    const presets = useListViewPresets({ objectType: OBJECT_TYPE, storage })
    expect(presets.names.value).toEqual([])
    expect(presets.save('A', { columnOrder: ['name'] })).toBe(true)
    expect(presets.save('B', { columnOrder: ['code'] })).toBe(true)
    expect(presets.names.value.sort()).toEqual(['A', 'B'])
    expect(presets.remove('A')).toBe(true)
    expect(presets.names.value).toEqual(['B'])
  })
})

describe('useViewPresetActions（页面级接线）', () => {
  let storage
  let presets

  beforeEach(() => {
    storage = createMemoryStorage()
    presets = useListViewPresets({ objectType: OBJECT_TYPE, storage })
  })

  function setup({ enabled = true, autoLoad = true } = {}) {
    const preferences = {
      prefs: ref({ columnOrder: ['name'], hidden: ['code'], width: { name: 200 } }),
      patch: vi.fn()
    }
    const pagination = { current: 3, pageSize: 20 }
    const paginationConfig = ref({ pageSizes: [10, 20, 50] })
    const filterValues = ref({ status: 'active' })
    const headerFilterValues = ref({ name: 'x' })
    const sortInfo = ref({ prop: 'created_at', order: 'desc' })
    const loadList = vi.fn()
    const actions = useViewPresetActions({
      presets,
      isEnabled: ref(enabled),
      preferences,
      pagination,
      paginationConfig,
      filterValues,
      headerFilterValues,
      sortInfo,
      loadList,
      autoLoad: () => autoLoad
    })
    return { ...actions, preferences, pagination, filterValues, headerFilterValues, sortInfo, loadList }
  }

  it('保存：快照覆盖列设置/分页/筛选/排序，并进入响应式清单', () => {
    const ctx = setup()
    expect(ctx.saveViewPreset('我的视图')).toBe(true)
    const stored = presets.store.get('我的视图')
    expect(stored).toMatchObject({
      columnOrder: ['name'],
      hidden: ['code'],
      width: { name: 200 },
      pageSize: 20,
      sort: { prop: 'created_at', order: 'desc' }
    })
    expect(stored.filters.panel).toEqual({ status: 'active' })
    expect(stored.filters.header).toEqual({ name: 'x' })
    expect(ctx.viewPresetNames.value).toContain('我的视图')
  })

  it('应用：列设置走 patch，分页复位，筛选/排序回填并重载', () => {
    const ctx = setup()
    ctx.saveViewPreset('A')
    ctx.preferences.prefs.value = { columnOrder: [], hidden: [], width: {} }
    ctx.pagination.current = 9
    ctx.pagination.pageSize = 50
    ctx.filterValues.value = {}
    ctx.headerFilterValues.value = {}
    ctx.sortInfo.value = { prop: null, order: null }
    ctx.loadList.mockClear()
    ctx.preferences.patch.mockClear()

    expect(ctx.applyViewPreset('A')).toBe(true)
    expect(ctx.preferences.patch).toHaveBeenCalledWith({
      columnOrder: ['name'],
      hidden: ['code'],
      width: { name: 200 },
      pageSize: 20,
      filters: { panel: { status: 'active' }, header: { name: 'x' } }
    })
    expect(ctx.pagination.pageSize).toBe(20)
    expect(ctx.pagination.current).toBe(1)
    expect(ctx.filterValues.value).toEqual({ status: 'active' })
    expect(ctx.headerFilterValues.value).toEqual({ name: 'x' })
    expect(ctx.sortInfo.value).toEqual({ prop: 'created_at', order: 'desc' })
    expect(ctx.loadList).toHaveBeenCalledTimes(1)
  })

  it('未启用偏好 / 视图不存在时保存与应用均返回 false 且无副作用', () => {
    const disabled = setup({ enabled: false })
    expect(disabled.saveViewPreset('A')).toBe(false)
    expect(disabled.applyViewPreset('A')).toBe(false)
    expect(disabled.preferences.patch).not.toHaveBeenCalled()
    expect(disabled.loadList).not.toHaveBeenCalled()

    const enabled = setup()
    expect(enabled.applyViewPreset('不存在')).toBe(false)
    expect(enabled.loadList).not.toHaveBeenCalled()
  })

  it('autoLoad=false 时应用视图不触发请求', () => {
    const ctx = setup({ autoLoad: false })
    ctx.saveViewPreset('A')
    expect(ctx.applyViewPreset('A')).toBe(true)
    expect(ctx.loadList).not.toHaveBeenCalled()
  })

  it('删除：存储移除且清单同步', () => {
    const ctx = setup()
    ctx.saveViewPreset('A')
    ctx.saveViewPreset('B')
    expect(ctx.deleteViewPreset('A')).toBe(true)
    expect(presets.store.get('A')).toBeNull()
    expect(ctx.viewPresetNames.value).toEqual(['B'])
  })
})