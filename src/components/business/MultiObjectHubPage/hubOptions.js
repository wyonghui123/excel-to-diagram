/**
 * hubOptions — 把对象 YAML 的 ui_view_config.hub 声明解析为 MOMP 的 pageOptions
 *
 * 背景
 *   单页 hub（菜单 page_type=multi_object_hub 且无 children）原先靠「一对象一个 Vue 壳」
 *   注入 MOMP 配置（物料 / 区划 / 位置 / 业务伙伴 / 作业日历 / 组织 六份近乎同构的壳）。
 *   收敛为数据驱动后，页面形态只在 YAML 里声明一次，本文件负责把它翻译成
 *   MultiObjectManagementPage 认识的 objectTypes + options。
 *
 * 声明契约（全部键）
 *   hub:
 *     object_types: [item_group, item]   # 右表 tab 顺序
 *     default_tab: item
 *     tabs: { item: 物料/服务 }          # objectType → 标签；缺省用 objectType
 *     state_key: materialManagerState    # 图表态暂存键
 *     disable_version_context: true      # 主数据页默认 true
 *     scope:                             # 左树
 *       type: hierarchy                  # 当前仅 hierarchy（HierarchyScopeTree）
 *       object: item_group               # 树查询的 BO
 *       scope_key: item                  # 写入 scopeIds 的键（受过滤 tab 名）
 *       parent_field: parent_id          # 缺省 parent_id
 *       label_field / code_field         # 节点显示字段；缺省 name / code
 *                                        # （无 name/code 的对象，如包装容器用 hu_no）
 *       flat: true                       # 扁平分类（无 parent 自引用）
 *       order_by: ''                     # 省略 = 组件默认按 code 排；'' = 保持后端顺序
 *       badge_field / badge_map          # 节点徽标（枚举值 → { label, type }）
 *       node_icon: none | folder | location | office
 *       paginate_all: true               # 循环分页拉全量（树数据超后端单页上限时）
 *       empty_text / search_placeholder
 *     filters:                           # 每个 tab 的范围过滤；缺省 = 不受左树影响
 *       item: { field: item_group_id }   # → item_group_id__in = effective ids
 *       handling_unit: { field: parent_hu_id, mode: direct }
 *                                        # mode: direct → 只取勾选节点自身（列直接子级）
 *       item_group: { mode: none }       # 显式声明「不过滤」（语义同缺省）
 *       party_archive:                   # 两段桥接：树选组 → 关系表 → 伙伴集合
 *         bridge:
 *           through: party_relation      # 中间 BO（异步查询）
 *           match_field: group_id        # 中间 BO 上承接 effective ids 的字段
 *           collect_field: party2_id     # 从中间 BO 取出的字段
 *           target_field: id             # 右表过滤字段（→ id__in）
 *           page_size: 500
 *           empty_sentinel: '-1'         # 选中但结果为空时的哨兵（防后端跳条件回退全量）
 *
 * 过滤口径
 *   effective = 勾选 ∪ 全部子孙（HierarchyScopeTree 已算好）。未勾选 → 不加过滤条件，
 *   后端返回全量；这是主数据页的业务预期（未选范围 = 看全部），不是空集守卫。
 *
 * 为什么未声明的 tab 也要显式给策略
 *   combinedFilters 是所有 tab 共享的 computed（按 tab 分派）。未声明策略的 tab 会落到
 *   useMultiObjectPage 的 _buildRelationshipFilters 默认分支，被注入 relationExtra 过滤
 *   参数 —— 对主数据对象是纯噪声。故未声明的一律给「返回原 filters」。
 */

import { FolderOpened, Location as LocationIcon, OfficeBuilding } from '@element-plus/icons-vue'
import { HierarchyScopeTree } from '@/components/business/HierarchyScopeTree'
import { isFeatureEnabled } from '@/utils/featureFlags'

// YAML 里不能用 JS 组件引用，故只允许枚举值；未登记的取值回退默认图标
const NODE_ICONS = {
  none: null,
  folder: FolderOpened,
  location: LocationIcon,
  office: OfficeBuilding
}

/** [OM-UI-P0] 空集哨兵唯一常量（后端唯一空集协议 = ids: []，前端集中转换为 '-1'） */
export const EMPTY_ID_SENTINEL = '-1'

/** [OM-UI-P0] 树视图协议枚举（集中一处；组件不做领域分支） */
export const TREE_VIEW_KINDS = Object.freeze(['org_hierarchy', 'position_hierarchy', 'bo_tree'])

const FORBIDDEN_VIEW_KEYS = ['legacy_fallback', 'source', 'scope_entity', 'view_field', 'badge_map']

function camelize(value) {
  return String(value).replace(/_(\w)/g, (_, c) => c.toUpperCase())
}

function pascalize(value) {
  const camel = camelize(value)
  return camel.charAt(0).toUpperCase() + camel.slice(1)
}

function buildTabs(tabsConfig, objectTypes) {
  const tabs = {}
  for (const objectType of objectTypes) {
    tabs[objectType] = { label: tabsConfig?.[objectType] || objectType }
  }
  return tabs
}

function normalizeBridge(rule, scopeKey, objectType) {
  const bridge = rule?.bridge
  if (!bridge?.through || !bridge?.collect_field) {
    console.error(`[hubOptions] ${objectType} 的 bridge 声明缺少 through/collect_field`)
    return null
  }
  return {
    objectType,
    scopeKey: bridge.scope_key || scopeKey,
    through: bridge.through,
    matchField: bridge.match_field || 'id',
    collectField: bridge.collect_field,
    targetField: bridge.target_field || 'id',
    pageSize: bridge.page_size || 500,
    // 空集哨兵: 后端 __in 收到空串会整体跳过条件 → 回退全量, 故「选中但无结果」必须显式表达
    emptySentinel: bridge.empty_sentinel === undefined ? '-1' : String(bridge.empty_sentinel)
  }
}

function buildFilterStrategies(filtersConfig, objectTypes, scopeKey, {
  bridgeIds, bridges, scopeResolveState = null, scopeResolve = null
}) {
  const strategies = {}
  for (const objectType of objectTypes) {
    const rule = filtersConfig?.[objectType]

    if (isResolveRule(rule, !!scopeResolve)) {
      strategies[objectType] = buildResolveStrategy(
        objectType, rule, scopeResolveState, scopeResolve)
      continue
    }

    if (rule?.bridge) {
      const bridge = normalizeBridge(rule, scopeKey, objectType)
      if (!bridge) {
        strategies[objectType] = (filters) => filters
        continue
      }
      bridges.push(bridge)
      strategies[objectType] = (filters) => {
        // bridgeIds[objectType] 由 MultiObjectHubPage 异步写入:
        //   null/undefined = 未选范围（全量）; [] = 选中但无关联（空集哨兵）
        const ids = bridgeIds?.[objectType]
        if (ids === null || ids === undefined) return filters
        const key = `${bridge.targetField}__in`
        if (!ids.length) return { ...filters, [key]: bridge.emptySentinel }
        return { ...filters, [key]: ids.join(',') }
      }
      continue
    }

    if (rule?.mode === 'none' || !rule?.field) {
      strategies[objectType] = (filters) => filters
      continue
    }
    strategies[objectType] = (filters, scopeIds) => {
      // mode: direct = 只取勾选节点自身（嵌套树逐层展开时列直接子级）；
      // 缺省 effective = 勾选 ∪ 全部子孙（主数据页的范围收窄口径）
      const scope = scopeIds?.[scopeKey]
      const ids = (rule.mode === 'direct' ? scope?.selected : scope?.effective) || []
      if (!ids.length) return filters
      return { ...filters, [`${rule.field}__in`]: ids.join(',') }
    }
  }
  return strategies
}

function buildScopeProps(scopeConfig, { scopeObject, scopeKey, idsKey, effectiveIdsKey }) {
  const props = {
    objectType: scopeObject,
    scopeKey,
    idsKey,
    effectiveIdsKey
  }
  if (scopeConfig.parent_field) props.parentField = scopeConfig.parent_field
  if (scopeConfig.label_field) props.labelField = scopeConfig.label_field
  if (scopeConfig.code_field) props.codeField = scopeConfig.code_field
  if (scopeConfig.flat) props.flat = true
  // order_by 区分「省略」与「空串」：省略 ⇒ 组件默认 code 排序；'' ⇒ 保持后端顺序
  if (scopeConfig.order_by !== undefined && scopeConfig.order_by !== null) {
    props.orderBy = scopeConfig.order_by
  }
  if (scopeConfig.empty_text) props.emptyText = scopeConfig.empty_text
  if (scopeConfig.search_placeholder) props.searchPlaceholder = scopeConfig.search_placeholder
  if (scopeConfig.badge_field) {
    props.badgeField = scopeConfig.badge_field
    props.badgeMap = scopeConfig.badge_map || {}
  }
  if (scopeConfig.node_icon !== undefined) {
    const icon = NODE_ICONS[scopeConfig.node_icon]
    props.nodeIcon = icon === undefined ? FolderOpened : icon
  }
  if (scopeConfig.paginate_all) props.paginateAll = true
  return props
}

function normalizeTreeViews(rawTreeViews, menuCode) {
  const treeViews = {}
  if (!rawTreeViews || typeof rawTreeViews !== 'object') return treeViews
  for (const [key, raw] of Object.entries(rawTreeViews)) {
    if (!raw || typeof raw !== 'object') {
      console.error(`[hubOptions] tree_views.${key} 声明必须是对象（menu=${menuCode}）`)
      continue
    }
    const viewKey = String(key || '').trim()
    const label = String(raw.label || '').trim()
    const kind = String(raw.kind || '').trim()
    const endpoint = String(raw.tree_endpoint || '').trim()
    const scopeKey = String(raw.scope_key || '').trim()
    const forbidden = FORBIDDEN_VIEW_KEYS.filter((k) => k in raw)
    if (forbidden.length) {
      console.error(`[hubOptions] tree_views.${key} 禁止声明来源/领域策略键: ${forbidden.join(', ')}`)
      continue
    }
    if (!viewKey || !label || !endpoint || !scopeKey || !TREE_VIEW_KINDS.includes(kind)) {
      console.error(`[hubOptions] tree_views.${key} 缺少必需字段或 kind 非法（menu=${menuCode}）`)
      continue
    }
    treeViews[viewKey] = {
      key: viewKey,
      label,
      kind,
      purpose: raw.purpose || '',
      hierarchyType: raw.hierarchy_type || '',
      object: raw.object || '',
      parentField: raw.parent_field || '',
      treeEndpoint: endpoint,
      method: String(raw.method || 'get').toLowerCase(),
      scopeKey,
      hierarchyId: raw.hierarchy_id ?? null,
      nodeIdField: raw.node_id_field || 'id',
      labelField: raw.label_field || 'name',
      codeField: raw.code_field || 'code',
      badgeFields: Array.isArray(raw.badge_fields) ? raw.badge_fields.filter(Boolean) : [],
      queryParams: raw.query_params && typeof raw.query_params === 'object' ? raw.query_params : {},
      searchParam: raw.search_param || '',
      rootParam: raw.root_param || '',
      searchPlaceholder: raw.search_placeholder || '',
      emptyText: raw.empty_text || ''
    }
  }
  return treeViews
}

function normalizeViewContext(raw, treeViews, objectTypes, menuCode) {
  if (!raw || typeof raw !== 'object') return null
  if (raw.enabled === false) return null
  const perspectives = []
  for (const item of raw.perspectives || []) {
    if (!item || typeof item !== 'object') continue
    const key = String(item.key || '').trim()
    const treeViewKeys = Array.isArray(item.tree_views)
      ? item.tree_views.filter((v) => typeof v === 'string' && treeViews[v])
      : []
    if (!key || !treeViewKeys.length) {
      console.error(`[hubOptions] view_context.perspective "${key}" 缺少合法 tree_views（menu=${menuCode}）`)
      continue
    }
    const defaultTreeView = treeViewKeys.includes(item.default_tree_view)
      ? item.default_tree_view
      : treeViewKeys[0]
    const tabs = Array.isArray(item.tabs)
      ? item.tabs.filter((t) => !objectTypes.length || objectTypes.includes(t))
      : []
    perspectives.push({
      key,
      label: String(item.label || key),
      treeViews: treeViewKeys,
      defaultTreeView,
      tabs
    })
  }
  if (!perspectives.length) {
    console.error(`[hubOptions] view_context 无合法 perspective（menu=${menuCode}）`)
    return null
  }
  const defaultPerspective = perspectives.some((p) => p.key === raw.default_perspective)
    ? raw.default_perspective
    : perspectives[0].key
  // [OM-UI-P3 2026-12-19] 通用管理入口声明（只读层级定义/版本等独立对象列表）
  let management = null
  if (raw.management && typeof raw.management === 'object' && raw.management.enabled !== false) {
    const mgmtTypes = Array.isArray(raw.management.object_types)
      ? raw.management.object_types.filter((t) => typeof t === 'string' && t.trim())
      : []
    if (mgmtTypes.length) {
      const defaultTab = mgmtTypes.includes(raw.management.default_tab)
        ? raw.management.default_tab
        : mgmtTypes[0]
      const rawTabs = raw.management.tabs && typeof raw.management.tabs === 'object'
        ? raw.management.tabs : {}
      const tabsMap = {}
      for (const ot of mgmtTypes) {
        tabsMap[ot] = { label: String(rawTabs[ot] || ot) }
      }
      management = {
        label: String(raw.management.label || '管理'),
        permission: String(raw.management.permission || ''),
        objectTypes: mgmtTypes,
        tabs: tabsMap,
        defaultTab,
        stateKey: String(raw.management.state_key || '')
      }
    }
  }
  // [OM-UI-P3 2026-12-19] 通用创建向导声明（3 步弹窗，写入口复用 action_runtime）
  let wizard = null
  if (raw.wizard && typeof raw.wizard === 'object' && raw.wizard.enabled !== false
      && raw.wizard.action && Array.isArray(raw.wizard.fields) && raw.wizard.fields.length) {
    const itemsRaw = raw.wizard.items && typeof raw.wizard.items === 'object'
      ? raw.wizard.items : {}
    wizard = {
      label: String(raw.wizard.label || '新建'),
      permission: String(raw.wizard.permission || ''),
      action: String(raw.wizard.action),
      successMessage: String(raw.wizard.success_message || '保存成功'),
      targetTab: String(raw.wizard.target_tab || ''),
      fields: raw.wizard.fields,
      items: Array.isArray(itemsRaw.item_fields) && itemsRaw.item_fields.length
        ? {
            label: String(itemsRaw.label || '明细'),
            addLabel: String(itemsRaw.add_label || '添加明细'),
            minItems: Number.isInteger(itemsRaw.min_items) ? itemsRaw.min_items : 0,
            itemFields: itemsRaw.item_fields
          }
        : null
    }
  }
  // [OM-UI-P3 2026-12-19] 运行时开关配置（只读绑定由页面拉取开关值后提供）
  let runtimeConfig = null
  if (raw.runtime_config && typeof raw.runtime_config === 'object'
      && raw.runtime_config.endpoint) {
    const bindings = Array.isArray(raw.runtime_config.readonly_bindings)
      ? raw.runtime_config.readonly_bindings
        .filter((b) => b && b.object && b.field && b.flag)
        .map((b) => ({
          objectType: String(b.object),
          field: String(b.field),
          flag: String(b.flag),
          hint: String(b.hint || ''),
          inactiveHint: String(b.inactive_hint || '')
        }))
      : []
    runtimeConfig = {
      endpoint: String(raw.runtime_config.endpoint),
      method: String(raw.runtime_config.method || 'get').toLowerCase(),
      readonlyBindings: bindings
    }
  }
  return {
    enabled: true,
    defaultPerspective,
    defaultAsOf: raw.default_as_of || 'today',
    allowHistory: raw.allow_history !== false,
    urlSync: raw.url_sync !== false,
    perspectives,
    management,
    wizard,
    runtimeConfig
  }
}

function normalizeScopeResolve(raw) {
  if (!raw || typeof raw !== 'object' || !String(raw.endpoint || '').trim()) return null
  return {
    endpoint: String(raw.endpoint).trim(),
    method: String(raw.method || 'post').toLowerCase(),
    includeDescendants: raw.include_descendants !== false,
    emptySentinel: raw.empty_sentinel === undefined || raw.empty_sentinel === null
      ? EMPTY_ID_SENTINEL
      : String(raw.empty_sentinel),
    paramsFromContext: raw.params_from_context || null
  }
}

/**
 * [OM-UI-P0] 统一 scope-resolve targets 归一化：数组或 {ids,count,truncated} → 统一对象。
 */
export function normalizeResolveTargets(rawTargets) {
  const result = {}
  if (!rawTargets || typeof rawTargets !== 'object') return result
  for (const [key, value] of Object.entries(rawTargets)) {
    if (Array.isArray(value)) {
      result[key] = { ids: value, count: value.length, truncated: false }
    } else if (value && typeof value === 'object') {
      const ids = Array.isArray(value.ids) ? value.ids : []
      result[key] = {
        ids,
        count: typeof value.count === 'number' ? value.count : ids.length,
        truncated: value.truncated === true
      }
    }
  }
  return result
}

/**
 * [OM-UI-P0] 树视图 + 当前上下文 → 请求参数（纯函数，便于单测与复用）。
 * @param {object} view 归一化后的 treeViews[viewKey]
 * @param {object} context useHubViewContext 状态（asOf/includeHistory）
 * @param {{ search?: string, rootId?: any }} extra
 */
export function resolveTreeSource(view, context = {}, extra = {}) {
  const source = view || {}
  const params = { ...(source.queryParams || {}) }
  if (source.purpose && params.purpose === undefined) params.purpose = source.purpose
  if (source.hierarchyType && params.hierarchy_type === undefined) {
    params.hierarchy_type = source.hierarchyType
  }
  if (source.hierarchyId != null && params.hierarchy_id === undefined) {
    params.hierarchy_id = source.hierarchyId
  }
  if (context.asOf && params.as_of === undefined) params.as_of = context.asOf
  if (context.includeHistory != null && params.include_history === undefined) {
    params.include_history = context.includeHistory ? '1' : '0'
  }
  if (extra.search && source.searchParam && params[source.searchParam] === undefined) {
    params[source.searchParam] = extra.search
  }
  if (extra.rootId != null && source.rootParam && params[source.rootParam] === undefined) {
    params[source.rootParam] = extra.rootId
  }
  return params
}

function buildResolveStrategy(objectType, rule, scopeResolveState, resolveConfig) {
  const sentinel = rule.empty_sentinel !== undefined && rule.empty_sentinel !== null
    ? String(rule.empty_sentinel)
    : (resolveConfig?.emptySentinel || EMPTY_ID_SENTINEL)
  const targetField = rule.target_field || rule.scope_field || rule.field || 'id'
  return (filters) => {
    const state = scopeResolveState
    if (!state || !state.status || state.status === 'idle') return filters
    const key = `${targetField}__in`
    if (state.status === 'pending' || state.status === 'error') {
      return { ...filters, [key]: sentinel }
    }
    const target = state.targets?.[objectType]
    const ids = Array.isArray(target) ? target : (target?.ids || [])
    if (!ids.length) return { ...filters, [key]: sentinel }
    return { ...filters, [key]: ids.join(',') }
  }
}

function isResolveRule(rule, hasScopeResolve) {
  if (!rule || typeof rule !== 'object' || !hasScopeResolve) return false
  if (rule.scope_resolve === true || rule.resolver === 'server') return true
  return !!rule.scope_field
}

/**
 * @param {object} hub - ui_view_config.hub
 * @param {{ menuCode?: string, bridgeIds?: object, scopeResolveState?: object, enableViewContext?: boolean }} ctx
 *   bridgeIds: 响应式容器（objectType → null | string[]），由调用方异步填充；
 *   含 bridge 声明的 tab 会读取它，故必须是同一引用而非拷贝。
 *   scopeResolveState: 可选的响应式范围解析状态（新视图模式使用，旧页面不传）。
 *   enableViewContext: 可选的特性开关覆盖（缺省读平台 featureFlags.mompViewContext）。
 * @returns {{ objectTypes: string[], options: object, bridges: Array } | null}
 *   声明不合法时返回 null（调用方回退通用列表）
 */
export function resolveHubOptions(hub, ctx = {}) {
  const { menuCode = '', bridgeIds = null, scopeResolveState = null } = ctx
  const rawObjectTypes = Array.isArray(hub?.object_types)
    ? hub.object_types.filter(Boolean)
    : []

  const declaredNewMode = !!(hub?.view_context || hub?.tree_views)
  const flagEnabled = ctx.enableViewContext !== undefined
    ? ctx.enableViewContext === true
    : isFeatureEnabled('mompViewContext')

  // 新模式未启用时的旧行为：返回原 object_types 与旧 scope 路径
  // （声明了 view_context 的 hub 在开关关闭时回退到旧 hub.scope 单对象单 tab，
  //  保证「关闭灰度 = 现行页面」）
  let objectTypes = rawObjectTypes
  if (declaredNewMode && !flagEnabled) {
    const legacyOss = hub?.scope?.object
    if (legacyOss && rawObjectTypes.includes(legacyOss)) {
      objectTypes = [legacyOss]
    }
  }
  if (!objectTypes.length) return null

  const scopeConfig = hub?.scope || {}
  if (scopeConfig.type && scopeConfig.type !== 'hierarchy') {
    console.error(`[hubOptions] 未支持的 scope.type="${scopeConfig.type}"（menu=${menuCode}）`)
    return null
  }

  const scopeObject = scopeConfig.object || objectTypes[0]
  const scopeKey = scopeConfig.scope_key || scopeObject
  if (!objectTypes.includes(scopeKey)) {
    console.error(`[hubOptions] scope_key="${scopeKey}" 不在 object_types 内（menu=${menuCode}）`)
    return null
  }

  // 动态键名与 HierarchyScopeTree 的既有约定完全一致：
  //   item_group → itemGroupIds / effectiveItemGroupIds
  const idsKey = `${camelize(scopeObject)}Ids`
  const effectiveIdsKey = `effective${pascalize(scopeObject)}Ids`

  // 新视图模式解析（仅声明且开关开启时生效；未声明时以下字段全部保持旧输出形状）
  let treeViews = null
  let viewContextConfig = null
  let scopeResolve = null
  let scopeKeys = objectTypes
  let newMode = false
  if (declaredNewMode && flagEnabled) {
    treeViews = normalizeTreeViews(hub?.tree_views, menuCode)
    if (Object.keys(treeViews).length) {
      viewContextConfig = normalizeViewContext(hub?.view_context, treeViews, objectTypes, menuCode)
      scopeResolve = normalizeScopeResolve(hub?.scope_resolve)
      if (viewContextConfig) {
        newMode = true
        const keys = new Set(objectTypes)
        Object.values(treeViews).forEach((view) => {
          if (view.scopeKey) keys.add(view.scopeKey)
        })
        scopeKeys = [...keys]
      }
    }
    if (!newMode) {
      console.error(`[hubOptions] 新视图配置不合法，回退旧 scope 路径（menu=${menuCode}）`)
    }
  }

  const bridges = []
  const strategies = buildFilterStrategies(hub?.filters, objectTypes, scopeKey, {
    bridgeIds,
    bridges,
    scopeResolveState: newMode ? scopeResolveState : null,
    scopeResolve: newMode ? scopeResolve : null
  })
  const options = {
    defaultTab: hub?.default_tab || objectTypes[0],
    tabs: buildTabs(hub?.tabs, objectTypes),
    stateKey: hub?.state_key,
    disableVersionContext: hub?.disable_version_context !== false,
    menuCodeProvider: () => menuCode,
    filterStrategies: strategies,
    scopeTree: {
      component: HierarchyScopeTree,
      props: buildScopeProps(scopeConfig, { scopeObject, scopeKey, idsKey, effectiveIdsKey }),
      events: {}
    },
    scopeAdapter: {
      handleScopeChange(scope, eventCtx) {
        // 新模式下按当前激活视图的 scopeKey 写入（事件内携带 idsKey/effectiveIdsKey）
        const activeKey = newMode ? eventCtx?.activeScopeKey : null
        const key = activeKey || scopeKey
        const target = eventCtx?.scopeIds?.[key]
        if (!target) return
        let selected
        let effective
        if (activeKey) {
          const selKey = `${camelize(activeKey)}Ids`
          const effKey = `effective${pascalize(activeKey)}Ids`
          selected = scope[selKey] || scope[`selected${pascalize(activeKey)}Ids`] || []
          effective = scope[effKey]?.length ? scope[effKey] : selected
        } else {
          selected = scope[idsKey] || []
          effective = scope[effectiveIdsKey]?.length ? scope[effectiveIdsKey] : selected
        }
        target.selected = selected
        target.effective = effective
      }
    }
  }

  if (newMode) {
    options.viewContextConfig = viewContextConfig
    options.treeViews = treeViews
    options.scopeKeys = scopeKeys
    options.scopeResolve = scopeResolve
    if (scopeResolveState) options.scopeResolveState = scopeResolveState
    if (ctx.viewContextState) options.viewContextState = ctx.viewContextState
  }

  return { objectTypes, options, bridges }
}
