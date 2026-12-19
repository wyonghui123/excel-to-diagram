import { describe, it, expect } from 'vitest'
import { reactive } from 'vue'
import { createHubViewContext } from '../useHubViewContext'

const CONFIG = {
  enabled: true,
  defaultPerspective: 'org',
  defaultAsOf: 'today',
  allowHistory: true,
  urlSync: true,
  perspectives: [
    {
      key: 'org',
      label: '组织视角',
      treeViews: ['security', 'management'],
      defaultTreeView: 'security',
      tabs: ['org', 'org_unit']
    },
    {
      key: 'position',
      label: '岗位视角',
      treeViews: ['position_reports_to'],
      defaultTreeView: 'position_reports_to',
      tabs: ['position']
    }
  ]
}

const TREE_VIEWS = {
  security: { label: '安全层级' },
  management: { label: '管理层级' },
  position_reports_to: { label: '岗位汇报线' }
}

function make(config = CONFIG, options = {}) {
  return reactive(createHubViewContext(config, {
    today: '2026-12-19',
    treeViews: TREE_VIEWS,
    ...options
  }))
}

describe('createHubViewContext', () => {
  it('缺省初始化：默认视角/架构/今天/非历史', () => {
    const ctx = make()
    expect(ctx.enabled).toBe(true)
    expect(ctx.perspective).toBe('org')
    expect(ctx.architecture).toBe('security')
    expect(ctx.asOf).toBe('2026-12-19')
    expect(ctx.includeHistory).toBe(false)
    expect(ctx.readonly).toBe(false)
    expect(ctx.contextKey).toBe('org|security|2026-12-19|0')
    expect(ctx.availablePerspectives).toEqual([
      { key: 'org', label: '组织视角' },
      { key: 'position', label: '岗位视角' }
    ])
    expect(ctx.availableViews).toEqual([
      { key: 'security', label: '安全层级' },
      { key: 'management', label: '管理层级' }
    ])
  })

  it('初始上下文注入优先于默认值', () => {
    const ctx = make(CONFIG, {
      initialState: {
        perspective: 'position',
        architecture: 'position_reports_to',
        asOf: '2026-01-01',
        includeHistory: true
      }
    })
    expect(ctx.perspective).toBe('position')
    expect(ctx.architecture).toBe('position_reports_to')
    expect(ctx.asOf).toBe('2026-01-01')
    expect(ctx.includeHistory).toBe(true)
    expect(ctx.readonly).toBe(true)
    expect(ctx.contextParams).toEqual({ as_of: '2026-01-01', include_history: '1' })
  })

  it('切换视角会回落到该视角默认架构；非法视角/架构被拒', () => {
    const ctx = make()
    expect(ctx.setPerspective('nope')).toBe(false)
    expect(ctx.perspective).toBe('org')
    expect(ctx.setPerspective('position')).toBe(true)
    expect(ctx.perspective).toBe('position')
    expect(ctx.architecture).toBe('position_reports_to')
    expect(ctx.setArchitecture('security')).toBe(false)
    expect(ctx.architecture).toBe('position_reports_to')
    expect(ctx.setPerspective('org')).toBe(true)
    expect(ctx.setArchitecture('management')).toBe(true)
    expect(ctx.architecture).toBe('management')
  })

  it('as_of 校验与只读判定（历史态），allow_history=false 只允许今天', () => {
    const ctx = make()
    expect(ctx.setAsOf('2026-13-40')).toBe(false)
    expect(ctx.asOf).toBe('2026-12-19')
    expect(ctx.setAsOf('2026-12-18')).toBe(true)
    expect(ctx.readonly).toBe(true)
    expect(ctx.setAsOf('2026-12-19')).toBe(true)
    expect(ctx.readonly).toBe(false)

    const strict = make({
      ...CONFIG,
      allowHistory: false
    })
    expect(strict.setAsOf('2026-12-18')).toBe(false)
    expect(strict.asOf).toBe('2026-12-19')
  })

  it('fixed 默认 as_of 直接进入历史只读态', () => {
    const ctx = make({ ...CONFIG, defaultAsOf: 'fixed:2026-06-30' })
    expect(ctx.asOf).toBe('2026-06-30')
    expect(ctx.readonly).toBe(true)
  })

  it('serialize/restore 版本化快照', () => {
    const ctx = make()
    ctx.setPerspective('position')
    ctx.setAsOf('2026-11-01')
    const snapshot = ctx.serialize()
    expect(snapshot).toEqual({
      v: 1,
      perspective: 'position',
      architecture: 'position_reports_to',
      asOf: '2026-11-01',
      includeHistory: false
    })

    const restored = make()
    expect(restored.restore(snapshot)).toBe(true)
    expect(restored.perspective).toBe('position')
    expect(restored.asOf).toBe('2026-11-01')

    const fresh = make()
    expect(fresh.restore('{"v":2,"perspective":"position"}')).toBe(false)
    expect(fresh.perspective).toBe('org')
  })

  it('URL query 同步（syncFromRoute / toRouteQuery，url_sync 可关）', () => {
    const ctx = make()
    expect(ctx.syncFromRoute({
      perspective: 'position',
      architecture: 'position_reports_to',
      as_of: '2026-12-01',
      include_history: '1'
    })).toBe(true)
    expect(ctx.perspective).toBe('position')
    expect(ctx.asOf).toBe('2026-12-01')
    expect(ctx.includeHistory).toBe(true)
    expect(ctx.toRouteQuery()).toEqual({
      perspective: 'position',
      architecture: 'position_reports_to',
      as_of: '2026-12-01',
      include_history: '1'
    })

    const noUrl = make({ ...CONFIG, urlSync: false })
    expect(noUrl.toRouteQuery()).toEqual({})
  })

  it('reset 回到默认；未配置时 enabled=false 且不接受切换', () => {
    const ctx = make()
    ctx.setPerspective('position')
    ctx.setAsOf('2026-01-01')
    ctx.reset()
    expect(ctx.perspective).toBe('org')
    expect(ctx.asOf).toBe('2026-12-19')

    const disabled = make(null)
    expect(disabled.enabled).toBe(false)
    expect(disabled.setPerspective('org')).toBe(false)
    expect(disabled.readonly).toBe(false)
  })

  it('contextKey 随上下文变化（用于脏 tab 刷新判定）', () => {
    const ctx = make()
    const keys = new Set([ctx.contextKey])
    ctx.setPerspective('position')
    keys.add(ctx.contextKey)
    ctx.setAsOf('2026-12-01')
    keys.add(ctx.contextKey)
    ctx.setIncludeHistory(true)
    keys.add(ctx.contextKey)
    expect(keys.size).toBe(4)
  })
})
