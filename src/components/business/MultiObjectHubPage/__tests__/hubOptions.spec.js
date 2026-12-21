import { describe, it, expect, vi } from 'vitest'
import {
  resolveHubOptions,
  resolveTreeSource,
  normalizeResolveTargets,
  EMPTY_ID_SENTINEL
} from '../hubOptions'

vi.mock('@/components/business/HierarchyScopeTree', () => ({
  HierarchyScopeTree: { name: 'HierarchyScopeTree' }
}))

const ITEM_HUB = {
  object_types: ['item_group', 'item'],
  default_tab: 'item',
  tabs: { item: '物料/服务', item_group: '物料组' },
  state_key: 'materialManagerState',
  disable_version_context: true,
  scope: {
    type: 'hierarchy',
    object: 'item_group',
    scope_key: 'item',
    parent_field: 'parent_id',
    order_by: '',
    empty_text: '暂无物料组数据'
  },
  filters: {
    item: { field: 'item_group_id' },
    item_group: { mode: 'none' }
  }
}

const CALENDAR_HUB = {
  object_types: ['calendar', 'calendar_day'],
  default_tab: 'calendar',
  tabs: { calendar: '作业日历', calendar_day: '日历例外日' },
  disable_version_context: true,
  scope: {
    type: 'hierarchy',
    object: 'calendar',
    scope_key: 'calendar',
    parent_field: 'parent_calendar_id',
    badge_field: 'parentId',
    badge_map: {
      __root__: { label: '基准', type: 'primary' },
      __fallback__: { label: '派生', type: 'info' }
    },
    node_icon: 'none'
  },
  filters: {
    calendar: { field: 'id' },
    calendar_day: { field: 'calendar_id' }
  }
}

describe('resolveHubOptions', () => {
  it('把 items hub 解析为 MOMP options', () => {
    const { objectTypes, options } = resolveHubOptions(ITEM_HUB, { menuCode: 'material-management' })

    expect(objectTypes).toEqual(['item_group', 'item'])
    expect(options.defaultTab).toBe('item')
    expect(options.tabs).toEqual({ item_group: { label: '物料组' }, item: { label: '物料/服务' } })
    expect(options.stateKey).toBe('materialManagerState')
    expect(options.disableVersionContext).toBe(true)
    expect(options.menuCodeProvider()).toBe('material-management')

    // 树：object 与过滤键不同名（item_group 树 → item tab）
    const scopeProps = options.scopeTree.props
    expect(scopeProps.objectType).toBe('item_group')
    expect(scopeProps.scopeKey).toBe('item')
    expect(scopeProps.idsKey).toBe('itemGroupIds')
    expect(scopeProps.effectiveIdsKey).toBe('effectiveItemGroupIds')
    expect(scopeProps.orderBy).toBe('')
  })

  it('未声明 order_by 时不覆盖组件默认排序', () => {
    const { options } = resolveHubOptions({ ...ITEM_HUB, scope: { object: 'item_group', scope_key: 'item' } })
    expect('orderBy' in options.scopeTree.props).toBe(false)
  })

  it('按 effective 生成 __in 过滤；未勾选则不过滤', () => {
    const { options } = resolveHubOptions(ITEM_HUB)
    const scopeIds = { item: { selected: [1], effective: [1, 2, 3] } }

    expect(options.filterStrategies.item({ status: 'active' }, scopeIds))
      .toEqual({ status: 'active', item_group_id__in: '1,2,3' })
    expect(options.filterStrategies.item({ status: 'active' }, { item: { selected: [], effective: [] } }))
      .toEqual({ status: 'active' })
  })

  it('mode: none 的 tab 原样返回 filters（避免落入关系过滤默认分支）', () => {
    const { options } = resolveHubOptions(ITEM_HUB)
    const filters = { status: 'active' }
    expect(options.filterStrategies.item_group(filters, { item: { effective: [9] } })).toBe(filters)
  })

  it('未声明策略的 tab 也返回原 filters', () => {
    const { options } = resolveHubOptions({ ...ITEM_HUB, filters: { item: { field: 'item_group_id' } } })
    const filters = {}
    expect(options.filterStrategies.item_group(filters, {})).toBe(filters)
  })

  it('mode: direct 只取勾选节点（嵌套容器树逐层列直接子级）', () => {
    const { options } = resolveHubOptions({
      object_types: ['handling_unit', 'handling_unit_item', 'hu_transaction'],
      default_tab: 'handling_unit',
      tabs: { handling_unit: '子容器', handling_unit_item: '容器内容', hu_transaction: '容器事件' },
      scope: {
        type: 'hierarchy',
        object: 'handling_unit',
        scope_key: 'handling_unit',
        parent_field: 'parent_hu_id',
        label_field: 'hu_no',
        code_field: 'hu_no'
      },
      filters: {
        handling_unit: { field: 'parent_hu_id', mode: 'direct' },
        handling_unit_item: { field: 'hu_id' },
        hu_transaction: { field: 'hu_id' }
      }
    })
    const scopeIds = { handling_unit: { selected: [1], effective: [1, 2, 3] } }

    // 子容器 tab：只列 1 的直接子级（parent_hu_id = 1）
    expect(options.filterStrategies.handling_unit({}, scopeIds))
      .toEqual({ parent_hu_id__in: '1' })
    // 内容 / 事件 tab：整棵子树
    expect(options.filterStrategies.handling_unit_item({}, scopeIds))
      .toEqual({ hu_id__in: '1,2,3' })
    expect(options.filterStrategies.hu_transaction({}, scopeIds))
      .toEqual({ hu_id__in: '1,2,3' })

    // 容器无 name/code，树节点显示字段必须是 hu_no
    expect(options.scopeTree.props.labelField).toBe('hu_no')
    expect(options.scopeTree.props.codeField).toBe('hu_no')
    expect(options.scopeTree.props.parentField).toBe('parent_hu_id')
    // 未勾选范围 = 全量，不是空集
    expect(options.filterStrategies.handling_unit({}, { handling_unit: { selected: [], effective: [] } }))
      .toEqual({})
  })

  it('scope-change 同步 selected / effective 到 scopeIds[scope_key]', () => {
    const { options } = resolveHubOptions(ITEM_HUB)
    const scopeIds = { item: { selected: [], effective: [] } }
    options.scopeAdapter.handleScopeChange(
      { itemGroupIds: [5], effectiveItemGroupIds: [5, 6] },
      { scopeIds }
    )
    expect(scopeIds.item).toEqual({ selected: [5], effective: [5, 6] })
  })

  it('effective 为空时回退 selected', () => {
    const { options } = resolveHubOptions(ITEM_HUB)
    const scopeIds = { item: { selected: [], effective: [] } }
    options.scopeAdapter.handleScopeChange({ itemGroupIds: [7] }, { scopeIds })
    expect(scopeIds.item).toEqual({ selected: [7], effective: [7] })
  })

  it('calendar hub：父字段覆盖 + 基准/派生徽标 + 两个 tab 的过滤字段', () => {
    const { options } = resolveHubOptions(CALENDAR_HUB, { menuCode: 'calendar-list' })
    const scopeProps = options.scopeTree.props

    expect(scopeProps.parentField).toBe('parent_calendar_id')
    expect(scopeProps.idsKey).toBe('calendarIds')
    expect(scopeProps.effectiveIdsKey).toBe('effectiveCalendarIds')
    expect(scopeProps.badgeField).toBe('parentId')
    expect(scopeProps.nodeIcon).toBe(null)

    const scopeIds = { calendar: { effective: [1, 2] } }
    expect(options.filterStrategies.calendar({}, scopeIds)).toEqual({ id__in: '1,2' })
    expect(options.filterStrategies.calendar_day({}, scopeIds)).toEqual({ calendar_id__in: '1,2' })
  })

  it('org hub：单对象自指范围 + 全量分页 + 组织图标', () => {
    const { objectTypes, options } = resolveHubOptions({
      object_types: ['org'],
      default_tab: 'org',
      state_key: 'orgManagerStateBeforeDiagram',
      scope: {
        type: 'hierarchy',
        object: 'org',
        scope_key: 'org',
        parent_field: 'parent_id',
        order_by: '',
        paginate_all: true,
        node_icon: 'office'
      },
      filters: { org: { field: 'id' } }
    }, { menuCode: 'org-management' })

    expect(objectTypes).toEqual(['org'])
    expect(options.scopeTree.props.paginateAll).toBe(true)
    expect(options.scopeTree.props.nodeIcon).toBeTruthy()
    expect(options.scopeTree.props.idsKey).toBe('orgIds')
    expect(options.scopeTree.props.effectiveIdsKey).toBe('effectiveOrgIds')

    expect(options.filterStrategies.org({}, { org: { effective: [3, 4] } }))
      .toEqual({ id__in: '3,4' })
    // 未勾选 = 全量（组织页业务预期，不是空集守卫）
    expect(options.filterStrategies.org({}, { org: { effective: [] } })).toEqual({})
  })

  it('object_types 为空 → null', () => {
    expect(resolveHubOptions({})).toBe(null)
    expect(resolveHubOptions({ object_types: [] })).toBe(null)
  })

  it('scope_key 不在 object_types 内 → null（配置错误不静默通过）', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
    const result = resolveHubOptions({ ...ITEM_HUB, scope: { object: 'item_group', scope_key: 'nope' } })
    expect(result).toBe(null)
    spy.mockRestore()
  })

  it('scope.type 非 hierarchy → null', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
    const result = resolveHubOptions({ ...ITEM_HUB, scope: { type: 'relation' } })
    expect(result).toBe(null)
    spy.mockRestore()
  })

  describe('bridge（两段桥接）', () => {
    const PARTY_HUB = {
      object_types: ['party_group', 'party_archive', 'party_relation'],
      default_tab: 'party_archive',
      scope: { type: 'hierarchy', object: 'party_group', scope_key: 'party_group', order_by: '' },
      filters: {
        party_archive: {
          bridge: {
            through: 'party_relation',
            match_field: 'group_id',
            collect_field: 'party2_id',
            target_field: 'id',
            page_size: 500,
            empty_sentinel: '-1'
          }
        },
        party_group: { mode: 'none' },
        party_relation: { mode: 'none' }
      }
    }

    it('暴露 bridge 描述符供页面异步执行', () => {
      const { bridges } = resolveHubOptions(PARTY_HUB, { bridgeIds: {} })
      expect(bridges).toHaveLength(1)
      expect(bridges[0]).toMatchObject({
        objectType: 'party_archive',
        scopeKey: 'party_group',
        through: 'party_relation',
        matchField: 'group_id',
        collectField: 'party2_id',
        targetField: 'id'
      })
    })

    it('桥接结果为空集时发哨兵，未选范围时不过滤', () => {
      const bridgeIds = { party_archive: null }
      const { options } = resolveHubOptions(PARTY_HUB, { bridgeIds })
      const strategy = options.filterStrategies.party_archive

      expect(strategy({})).toEqual({})  // 未选组 → 全量

      bridgeIds.party_archive = ['9', '10']
      expect(strategy({})).toEqual({ id__in: '9,10' })

      bridgeIds.party_archive = []
      expect(strategy({})).toEqual({ id__in: '-1' })  // 选中但无关联 → 空集哨兵
    })

    it('组 / 关系 tab 不随左树收窄', () => {
      const { options } = resolveHubOptions(PARTY_HUB, { bridgeIds: {} })
      expect(options.filterStrategies.party_group({ page: 1 })).toEqual({ page: 1 })
      expect(options.filterStrategies.party_relation({ page: 1 })).toEqual({ page: 1 })
    })

    it('bridge 缺 through/collect_field 时降级为不过滤', () => {
      const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
      const { bridges, options } = resolveHubOptions({
        ...PARTY_HUB,
        filters: { party_archive: { bridge: { through: 'party_relation' } } }
      }, { bridgeIds: {} })
      expect(bridges).toHaveLength(0)
      expect(options.filterStrategies.party_archive({})).toEqual({})
      spy.mockRestore()
    })
  })

  describe('view_context / tree_views / scope_resolve（OM-UI-P0）', () => {
    const NEW_HUB = {
      object_types: ['demo', 'demo_unit', 'demo_role'],
      default_tab: 'demo',
      tabs: { demo: '演示', demo_unit: '演示单元', demo_role: '角色' },
      state_key: 'demoState',
      disable_version_context: true,
      scope: { type: 'hierarchy', object: 'demo', scope_key: 'demo', parent_field: 'parent_id' },
      view_context: {
        enabled: true,
        default_perspective: 'org',
        default_as_of: 'today',
        allow_history: true,
        perspectives: [
          {
            key: 'org',
            label: '组织视角',
            tree_views: ['security', 'units'],
            default_tree_view: 'security',
            tabs: ['demo', 'demo_unit', 'demo_role']
          }
        ]
      },
      tree_views: {
        security: {
          label: '安全层级',
          kind: 'org_hierarchy',
          purpose: 'security',
          tree_endpoint: '/api/v1/demo/tree',
          scope_key: 'security',
          node_id_field: 'id',
          label_field: 'name',
          code_field: 'code',
          badge_fields: ['status'],
          query_params: { view: 'security' },
          root_param: 'root_id'
        },
        units: {
          label: '单元树',
          kind: 'bo_tree',
          tree_endpoint: '/api/v1/demo/units/tree',
          scope_key: 'units'
        }
      },
      scope_resolve: {
        endpoint: '/api/v1/demo/scope-resolve',
        method: 'POST',
        include_descendants: true
      },
      filters: {
        demo: { field: 'id', scope_field: 'id', mode: 'effective', scope_resolve: true },
        demo_unit: { scope_field: 'org_id' },
        demo_role: { scope_field: 'org_id', target_field: 'org_id' }
      }
    }

    it('旧配置输出不含新字段（旧 6 hub 零回归）', () => {
      const { options } = resolveHubOptions(ITEM_HUB)
      expect('viewContextConfig' in options).toBe(false)
      expect('treeViews' in options).toBe(false)
      expect('scopeResolve' in options).toBe(false)
      expect('scopeKeys' in options).toBe(false)
    })

    it('开关关闭时回退旧 scope 单对象单 tab（不启用新字段）', () => {
      const { objectTypes, options } = resolveHubOptions(NEW_HUB, { enableViewContext: false })
      expect(objectTypes).toEqual(['demo'])
      expect('viewContextConfig' in options).toBe(false)
      // 旧过滤仍按 field 生效
      expect(options.filterStrategies.demo({}, { demo: { effective: [1, 2] } }))
        .toEqual({ id__in: '1,2' })
    })

    it('解析 viewContextConfig / treeViews / scopeKeys / scopeResolve', () => {
      const resolveState = { status: 'idle', targets: {} }
      const { objectTypes, options } = resolveHubOptions(NEW_HUB, {
        enableViewContext: true,
        scopeResolveState: resolveState
      })
      expect(objectTypes).toEqual(['demo', 'demo_unit', 'demo_role'])
      expect(options.viewContextConfig).toMatchObject({
        enabled: true,
        defaultPerspective: 'org',
        allowHistory: true,
        urlSync: true
      })
      expect(options.viewContextConfig.perspectives[0]).toMatchObject({
        key: 'org',
        label: '组织视角',
        treeViews: ['security', 'units'],
        defaultTreeView: 'security',
        tabs: ['demo', 'demo_unit', 'demo_role']
      })
      expect(Object.keys(options.treeViews)).toEqual(['security', 'units'])
      expect(options.treeViews.security).toMatchObject({
        key: 'security',
        label: '安全层级',
        kind: 'org_hierarchy',
        purpose: 'security',
        treeEndpoint: '/api/v1/demo/tree',
        method: 'get',
        scopeKey: 'security',
        labelField: 'name',
        codeField: 'code',
        badgeFields: ['status'],
        rootParam: 'root_id'
      })
      expect(options.scopeKeys).toEqual(['demo', 'demo_unit', 'demo_role', 'security', 'units'])
      expect(options.scopeResolve).toMatchObject({
        endpoint: '/api/v1/demo/scope-resolve',
        method: 'post',
        includeDescendants: true,
        emptySentinel: EMPTY_ID_SENTINEL
      })
    })

    it('非法 tree_view（缺 label/kind 非法/含来源键）被跳过并报错', () => {
      const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
      const hub = {
        ...NEW_HUB,
        tree_views: {
          security: NEW_HUB.tree_views.security,
          bad_kind: { label: '坏', kind: 'nope', tree_endpoint: '/x', scope_key: 'bad' },
          no_label: { kind: 'org_hierarchy', tree_endpoint: '/x', scope_key: 'x' },
          legacy: {
            label: '来源', kind: 'org_hierarchy', tree_endpoint: '/x',
            scope_key: 'legacy', legacy_fallback: true
          }
        }
      }
      const { options } = resolveHubOptions(hub, { enableViewContext: true })
      expect(Object.keys(options.treeViews)).toEqual(['security'])
      expect(spy).toHaveBeenCalled()
      spy.mockRestore()
    })

    it('无合法 perspective 时回退旧路径', () => {
      const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
      const hub = {
        ...NEW_HUB,
        view_context: { enabled: true, perspectives: [{ key: 'org', label: '组织', tree_views: ['missing'] }] }
      }
      const { options } = resolveHubOptions(hub, { enableViewContext: true })
      expect('viewContextConfig' in options).toBe(false)
      spy.mockRestore()
    })

    it('scope_resolve 过滤策略：idle 全量 / pending/error 哨兵 / ready ids / 空集哨兵', () => {
      const state = { status: 'idle', targets: {} }
      const { options } = resolveHubOptions(NEW_HUB, {
        enableViewContext: true,
        scopeResolveState: state
      })
      const strategy = options.filterStrategies.demo
      expect(strategy({ status: 'active' })).toEqual({ status: 'active' })

      state.status = 'pending'
      expect(strategy({ status: 'active' }))
        .toEqual({ status: 'active', id__in: EMPTY_ID_SENTINEL })

      state.status = 'error'
      expect(strategy({})).toEqual({ id__in: EMPTY_ID_SENTINEL })

      state.status = 'ready'
      state.targets = { demo: { ids: [1, 2], count: 2, truncated: false } }
      expect(strategy({})).toEqual({ id__in: '1,2' })

      state.targets = { demo: { ids: [], count: 0, truncated: false } }
      expect(strategy({})).toEqual({ id__in: EMPTY_ID_SENTINEL })
      // 其他目标按自身 scope_field/target_field 取值
      state.targets = { demo_unit: { ids: [8] }, demo_role: { ids: [9, 10] } }
      expect(options.filterStrategies.demo_unit({})).toEqual({ org_id__in: '8' })
      expect(options.filterStrategies.demo_role({})).toEqual({ org_id__in: '9,10' })
    })

    it('management 标签映射与 runtime binding inactiveHint 解析', () => {
      const hub = {
        ...NEW_HUB,
        view_context: {
          ...NEW_HUB.view_context,
          management: {
            enabled: true,
            label: '层级管理',
            permission: 'org_hierarchy:read',
            object_types: ['demo_def', 'demo_ver'],
            tabs: { demo_def: '定义', demo_ver: '版本' },
            default_tab: 'demo_def',
            state_key: 'demoManageState'
          },
          runtime_config: {
            endpoint: '/api/v1/demo/runtime-config',
            readonly_bindings: [
              {
                object: 'demo',
                field: 'parent_id',
                flag: 'demo_enforced',
                hint: '开关开启提示',
                inactive_hint: '开关关闭兼容提示'
              }
            ]
          }
        }
      }
      const { options } = resolveHubOptions(hub, { enableViewContext: true })
      expect(options.viewContextConfig.management).toMatchObject({
        label: '层级管理',
        permission: 'org_hierarchy:read',
        objectTypes: ['demo_def', 'demo_ver'],
        tabs: { demo_def: { label: '定义' }, demo_ver: { label: '版本' } },
        defaultTab: 'demo_def',
        stateKey: 'demoManageState'
      })
      expect(options.viewContextConfig.runtimeConfig.readonlyBindings[0]).toMatchObject({
        objectType: 'demo',
        field: 'parent_id',
        flag: 'demo_enforced',
        hint: '开关开启提示',
        inactiveHint: '开关关闭兼容提示'
      })
      // 未声明 tabs 标签时回退对象 key（保持旧行为）
      const hubNoTabs = {
        ...hub,
        view_context: {
          ...hub.view_context,
          management: { ...hub.view_context.management, tabs: undefined }
        }
      }
      const fallback = resolveHubOptions(hubNoTabs, { enableViewContext: true })
      expect(fallback.options.viewContextConfig.management.tabs.demo_def).toEqual({ label: 'demo_def' })
    })

    it('新 scopeAdapter 按 activeScopeKey 写入对应 scopeIds 桶', () => {
      const { options } = resolveHubOptions(NEW_HUB, { enableViewContext: true })
      const scopeIds = { security: { selected: [], effective: [] }, demo: { selected: [], effective: [] } }
      options.scopeAdapter.handleScopeChange(
        { securityIds: [3], effectiveSecurityIds: [3, 4] },
        { scopeIds, activeScopeKey: 'security' }
      )
      expect(scopeIds.security).toEqual({ selected: [3], effective: [3, 4] })
      expect(scopeIds.demo).toEqual({ selected: [], effective: [] })
    })
  })
})

describe('resolveTreeSource / normalizeResolveTargets', () => {
  const VIEW = {
    queryParams: { view: 'security' },
    purpose: 'security',
    hierarchyType: '',
    hierarchyId: null,
    searchParam: 'search',
    rootParam: 'root_id'
  }

  it('合并声明参数与上下文/搜索/根节点', () => {
    expect(resolveTreeSource(VIEW, { asOf: '2026-12-19', includeHistory: true }))
      .toEqual({
        view: 'security',
        purpose: 'security',
        as_of: '2026-12-19',
        include_history: '1'
      })
    expect(resolveTreeSource(VIEW, { asOf: '2026-12-19', includeHistory: false },
      { search: '总部', rootId: 10 }))
      .toEqual({
        view: 'security',
        purpose: 'security',
        as_of: '2026-12-19',
        include_history: '0',
        search: '总部',
        root_id: 10
      })
  })

  it('targets 归一化兼容数组与对象两种形态', () => {
    expect(normalizeResolveTargets({
      org: [1, 2],
      role: { ids: [3], count: 1, truncated: true }
    })).toEqual({
      org: { ids: [1, 2], count: 2, truncated: false },
      role: { ids: [3], count: 1, truncated: true }
    })
  })
})
