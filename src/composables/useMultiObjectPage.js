/**
 * useMultiObjectPage — 通用多对象管理页面的核心逻辑
 *
 * ============================================================
 *  元数据驱动架构（Metadata-Driven Architecture）
 * ============================================================
 *
 * 【设计原则】
 *   本 composable 是通用模块，只依赖输入参数 `objectTypes: string[]`，
 *   所有过滤逻辑、层级关系、FK 映射均从元数据自动推导，不包含任何硬编码。
 *
 * 【输入】
 *   - objectTypes: string[]          例如 ['domain', 'sub_domain', 'service_module', 'business_object', 'relationship']
 *   - config.defaultTab              默认激活 Tab
 *   - config.tabs[type].label        自定义 Tab 标签（可选，否则从 hierarchyTypes.getLabel 取）
 *   - config.customFilterBuilders    非层级、非关系类型的自定义过滤构建器
 *
 * 【元数据来源】
 *   1. hierarchies.yaml (via useHierarchyTypes)
 *      - levels:            product → version → domain → sub_domain → service_module → business_object
 *      - getParentType():   返回父对象类型
 *      - getChildType():    返回子对象类型
 *      - getLevelIndex():   返回层级索引
 *
 *   2. 各对象 YAML (via filterFlow + cross_table_filters)
 *      - globalFilters:     自动检测 ≥2 个对象共有的 cross_table_filter → 全局过滤
 *
 *   3. relationship.yaml
 *      - 关系类型(relation_code)
 *      - 备注类型(category_types)：通过 cross_table_filters 的 annotation_category EXISTS 子查询实现
 *
 * 【过滤映射模型（完全元数据驱动）】
 *
 *   对象树                          Tab 过滤机制
 *   ─────────                      ──────────────
 *   产品(product)
 *   └─ 版本(version)               version_id → versionContext 上下文过滤（全局）
 *      ├─ 领域(domain)      ───→   domain Tab:     id__in = [选中的 domain IDs]
 *      │                           sub_domain Tab: domain_id__in = [选中的 domain IDs]
 *      │                                           ↑ FK: {parentType}_id 自动推导
 *      ├─ 子领域(sub_domain) ──→   sub_domain Tab: id__in = [选中的 sub_domain IDs]
 *      │                           service_module Tab: sub_domain_id__in = [选中的 sub_domain IDs]
 *      ├─ 服务模块(svc_mod)  ──→   service_module Tab: id__in = [选中的 SM IDs]
 *      │                           business_object Tab: service_module_id__in = [选中的 SM IDs]
 *      │                           ↑ 业务对象是服务模块的 composition 关系（getChildren）
 *      └─ 业务对象(bo)       ──→   business_object Tab: id__in = [选中的 BO IDs]
 *
 *   关系(relationship)      ──→   relationship Tab: relation_code__in + category_types__in
 *                                ↑ 关系通过关联类型(relation_code)区分，独立于层级树
 *
 *   【过滤优先级】每个 Tab 的过滤策略（_buildHierarchyFilters）：
 *     1. 直接选区:   typeScope.selected → id__in
 *     2. 有效选区:   typeScope.effective → id__in
 *     3. 父级 FK:    parentType.selected/effective → {parentType}_id__in
 *        （FK 字段名约定：{父对象类型}_id，如 parentType='service_module' → FK='service_module_id'）
 *
 *   【composition 关系】（业务对象 ⇄ 服务模块）
 *     - business_object 是 service_module 的 composition 子对象
 *     - BO Tab 过滤: service_module_id__in → 本质是 getChildren（通过 FK 查询子对象）
 *     - SM Tab 过滤: id__in → SM 本身直接选中
 *     - 对象树不加载 BO 节点（仅加载 domain → sub_domain → service_module），BO 通过 FK 间接体现
 *
 *   全局过滤(globalFilters):
 *     - annotation_category__in → 自动检测：cross_table_filter 出现在 ≥2 个对象 YAML 中
 *     - 仅对非 relationship 且声明了 cross_table_filters 的对象生效
 *
 * 【关联关系机制】（关系 Tab）
 *   - 关系(relationship) 通过 relation_code（关联类型）区分，独立于层级树
 *   - source_bo_id / target_bo_id 关联双方业务对象
 *   - 支持 realtion_code__in / category_types__in / filterRelationCodes 组合过滤
 *
 * 【关键约定】
 *   - FK 命名: {parentObjectType}_id（如 domain_id, service_module_id）
 *   - API 过滤参数: {fk_field}__in（如 domain_id__in）
 *   - 对象树 scope 事件约定: selected{Type}Ids + effective{Type}Ids（如 selectedDomainIds）
 *   - 此约定是元数据驱动的核心，打破了层级、对象类型的硬编码依赖
 *
 * 【使用示例】
 *   const page = useMultiObjectPage(
 *     ['domain', 'sub_domain', 'service_module', 'business_object', 'relationship'],
 *     { defaultTab: 'relationship' }
 *   )
 *   // page.activeTab, page.tabs, page.combinedFilters, page.handleScopeChange, ...
 */
import { ref, computed, watch, reactive, provide } from 'vue'
import { useVersionContext } from './useVersionContext'
import { useFilterFlow } from './useFilterFlow'
import { useContextFilterSource } from './filterSources/useContextFilterSource'
import { useScopeFilterSource } from './filterSources/useScopeFilterSource'
import { useHierarchyTypes } from './useHierarchyTypes'
import * as hierarchyService from '@/services/meta/hierarchyService'
import { stripIdPrefix } from '@/services/meta/archDataConverter'
import { useAuthStore } from '@/stores/authStore'
import { can } from '@/services/domain/P02/permissionService'

/**
 * 约定：FK 字段命名 = 父对象类型 + '_id'
 *
 * 从 hierarchies.yaml 的 foreign_key_field 可知:
 *   business_object → service_module_id (parent: service_module)
 *   service_module  → sub_domain_id     (parent: sub_domain)
 *   sub_domain      → domain_id         (parent: domain)
 *   domain          → version_id        (parent: version)
 *
 * 因此通用推导: getFKField(type) = getParentType(type) + '_id'
 *
 * @deprecated 使用 hierarchyService.getFKField(levels, type) 替代
 */

/**
 * 判断是否为层级对象类型（product/version 除外，它们在树外由 versionContext 管理）
 * 层级类型 = 从 domain 到 business_object 的所有 hierarchy levels
 *
 * @deprecated 使用 hierarchyService.isHierarchyType(levels, type) 替代
 */

export function useMultiObjectPage(objectTypes, config = {}, coordinator = null) {
  const hierarchyTypes = useHierarchyTypes()
  const metaObjectRef = ref(null)
  provide('metaObject', metaObjectRef)

  // [MOMP 通用化 2026-08-30] 注入扩展点常量
  //   disableVersionContext: 组织页等无需版本上下文的页面设为 true，
  //     使 baseFilters 不含版本/产品过滤、canImport/Export/ShowChart/Refresh 去掉
  //     selectedVersionId 前置、保存/恢复图表状态时跳过版本上下文。
  const disableVersionContext = config.disableVersionContext === true
  // stateKey: 替代硬编码的图表状态暂存 key，组织页用 'orgManagerStateBeforeDiagram'
  const stateRestoreKey = config.stateKey || 'archManagerStateBeforeDiagram'

  // 便捷引用：层级配置数组（供 hierarchyService 纯函数使用）
  const levels = hierarchyTypes.levels

  // ============================================================
  //  Tab 状态
  // ============================================================
  const activeTab = ref(config.defaultTab || objectTypes[0])

  const tabs = computed(() => {
    if (!objectTypes || !objectTypes.length) return []
    return objectTypes
      .filter(Boolean)
      .map(type => ({
        name: type,
        label: config.tabs?.[type]?.label || hierarchyService.getLabel(levels.value, type),
        icon: hierarchyService.getIcon(levels.value, type)
      }))
      .filter(Boolean)
  })

  // ============================================================
  //  版本上下文（全局，控制 version_id 过滤）
  // ============================================================
  const versionContext = useVersionContext({
    autoLoadProducts: true,
    autoRestore: true
  })

  const filterFlow = useFilterFlow({
    aggregator: { strategy: 'merge' },
    autoRefreshDependencies: true,
    refreshMode: 'debounced',
    refreshDebounce: 300
  })

  const contextSource = useContextFilterSource({
    id: 'version-context',
    contextField: 'version_id',
    label: '版本'
  })
  filterFlow.registerSource(contextSource.source)

  const scopeSource = useScopeFilterSource({
    id: 'multi-object-scope',
    label: 'Scope',
    metaObject: metaObjectRef
  })
  filterFlow.registerSource(scopeSource.source)

  watch(
    () => versionContext.selectedVersionId.value,
    (newId) => {
      if (newId) {
        contextSource.setContext(newId)
      }
    },
    { immediate: true }
  )

  // ============================================================
  //  Scope 选区状态（元数据驱动：按输入的 objectTypes 动态生成）
  // ============================================================
  // [OM-UI-P0 2026-12-19] scopeKeys：新视图模式的树视图 scopeKey 可能不等于任何 tab 对象类型，
  //   动态并入 scopeIds 桶（未传 scopeKeys 时与旧对象类型集合完全一致）。
  const extraScopeKeys = Array.isArray(config.scopeKeys)
    ? config.scopeKeys.filter(k => typeof k === 'string' && k && !objectTypes.includes(k))
    : []
  const allScopeKeys = [...new Set([...objectTypes, ...extraScopeKeys])]

  const scopeIds = reactive({})
  allScopeKeys.forEach(type => {
    scopeIds[type] = { selected: [], effective: [] }
  })
  scopeIds.globalFilters = {}
  scopeIds.relationExtra = { relationCodes: [], relationIds: [], categoryTypes: [], filterRelationCodes: [] }

  const hasScopeSelection = computed(() => {
    return allScopeKeys.some(type => {
      const ids = scopeIds[type]
      return ids && (ids.selected.length > 0 || ids.effective.length > 0)
    }) || scopeIds.relationExtra.relationCodes.length > 0
  })

  /**
   * 动态过滤键列表（元数据驱动）
   *
   * 用于在构建 combinedFilters 时，先清除 filterFlow 中已存在的 scope 相关过滤键，
   * 再从 scopeIds 重新构建，确保 scope 过滤始终是最新且一致的。
   *
   * 包含：
   *   - id__in（所有层级类型）
   *   - {parentType}_id__in（FK 过滤，从 hierarchyTypes.getParentType 推导）
   *   - relation_*（关系类型过滤）
   *   - annotation_*（全局过滤）
   *   - scopeSource 内部键
   */
  const scopeFilterKeys = computed(() => {
    const keys = new Set()

    keys.add('id__in')
    keys.add('annotation_category__in')
    keys.add('annotation_categories')
    keys.add('relation_code__in')
    keys.add('category_types__in')
    keys.add('category_types')
    keys.add('relation_codes')
    keys.add('filter_relation_codes')
    keys.add('source_bo_ids')
    keys.add('target_bo_ids')

    objectTypes.filter(t => hierarchyService.isHierarchyType(levels.value, t)).forEach(type => {
      const parentType = hierarchyService.getParentType(levels.value, type)
      if (parentType) {
        keys.add(`${parentType}_id__in`)
      }
      const mappings = hierarchyService.getFilterMappings(levels.value, type)
      mappings.forEach(m => {
        if (m.trigger === 'parent' || m.trigger === 'entity_scope') {
          keys.add(`${m.filter_field}__in`)
        }
      })
    })

    const assocMappings = hierarchyService.getFilterMappings(levels.value, 'relationship')
    assocMappings.forEach(m => {
      if (m.trigger === 'entity_scope') {
        keys.add(`${m.filter_field}__in`)
      }
    })

    return [...keys]
  })

  // ============================================================
  //  合并过滤（元数据驱动 + precompute 所有 Tab）
  //
  //  tabFilters: scopeIds 变更时一次性计算所有 objectType 的 per-type 过滤 delta
  //  combinedFilters: 合并 base + global + precomputed per-type delta
  // ============================================================
  // [FIX v3.18] 强制重算计数器 + 显式 watch relationExtra 的每个属性：
  //   Vue 3 的 watch 对 reactive object 的 deep 模式有时不触发（特别是在 cross-module reactive proxy
  //   传递场景下，buildAssociationFilterParams 内部读取的属性未被 computed 追踪到）。
  //   显式 watch 每个属性确保 watch 必触发；computed 显式读取 + Object.assign snapshot
  //   确保重新计算时拿到最新值。
  const tabFiltersVersion = ref(0)
  const tabFilters = computed(() => {
    // 显式读取计数 → 让 computed 依赖此 ref
    void tabFiltersVersion.value
    const result = {}
    objectTypes.forEach(type => {
      result[type] = _computeTypeFilters(type)
    })
    return result
  })

  // 显式 watch relationExtra 的每个属性（避免 deep watch 不触发的问题）
  watch(
    [
      () => scopeIds.relationExtra.relationIds,
      () => scopeIds.relationExtra.relationCodes,
      () => scopeIds.relationExtra.categoryTypes,
      () => scopeIds.relationExtra.filterRelationCodes
    ],
    () => {
      tabFiltersVersion.value++
    }
  )

  function _computeTypeFilters(objectType) {
    const filters = {}

    // [MOMP 通用化 2026-08-30] filterStrategies 优先级最高（比 customFilterBuilders 更优先），
    //   供组织管理页等非层级对象页注入按类型过滤策略。组织页在此做
    //   effective 非空→id__in / 空→id__in 空集守卫，确保未选组织时绝不回退全量加载。
    if (config.filterStrategies?.[objectType]) {
      return config.filterStrategies[objectType](filters, scopeIds)
    }

    if (config.customFilterBuilders?.[objectType]) {
      return config.customFilterBuilders[objectType](filters, scopeIds)
    }

    if (hierarchyService.isAssociation(levels.value, objectType)) {
      return _buildAssociationFilters(filters)
    }

    if (hierarchyService.isEntity(levels.value, objectType)) {
      return _buildHierarchyFilters(filters, objectType)
    }

    return _buildRelationshipFilters(filters)
  }

  const combinedFilters = computed(() => {
    const baseFilters = filterFlow.combinedFilters.value
    const filters = { ...baseFilters }

    scopeFilterKeys.value.forEach(k => delete filters[k])

    const globalFilters = scopeIds.globalFilters
    Object.keys(globalFilters).forEach(key => {
      const val = globalFilters[key]
      if (Array.isArray(val) && val.length > 0) {
        filters[`${key}__in`] = val.join(',')
      }
    })

    const currentType = activeTab.value
    if (!currentType) return filters

    const typeDelta = { ...(tabFilters.value[currentType] || {}) }
    if (hierarchyService.isEntity(levels.value, currentType)) {
      const scope = scopeIds[currentType]
      if (scope && (scope.selected.length > 0 || scope.effective.length > 0)) {
        const parentType = hierarchyService.getParentType(levels.value, currentType)
        if (parentType) {
          delete typeDelta[`${parentType}_id__in`]
        }
      }
    }

    const final = { ...filters, ...typeDelta }
    return final
  })

  /**
   * 构建层级过滤（完全元数据驱动）
   *
   * 过滤优先级:
   *  1. typeScope.selected → id__in          （直接选中）
   *  2. typeScope.effective → id__in         （树计算的有效范围）
   *  3. parentScope → {parentType}_id__in    （父级 FK 回退，composition/getChildren）
   *
   * FK 字段从 hierarchyTypes.getParentType() 推导:
   *   目标类型 → 父类型 → FK={父类型}_id
   *   例: business_object → service_module → FK=service_module_id
   *
   * @param {object} filters     - 当前过滤对象（已包含 version_id 等基础过滤）
   * @param {string} objectType  - 当前 Tab 的对象类型
   * @returns {object} 更新后的过滤对象
   */
  function _buildHierarchyFilters(filters, objectType) {
    const result = hierarchyService.buildHierarchyFilterParams({
      levels: levels.value,
      scopeIds,
      objectType
    })
    return { ...filters, ...result }
  }

  /**
   * 构建关系过滤（回退逻辑，当 hierarchyTypes 不提供 filter_mappings 时使用）
   *
   * [FIX v3.18] 显式读取 relationExtra 嵌套属性：
   *   与 _buildAssociationFilters 对齐。跨模块 reactive proxy 传递时，
   *   Vue 3 的 computed 深度依赖追踪会丢失，必须在 computed 上下文中
   *   显式 read 这些属性才能让 tabFilters 在 watch 触发后正确重算。
   */
  function _buildRelationshipFilters(filters) {
    const re = scopeIds.relationExtra
    const relationExtraSnapshot = {
      relationIds: re.relationIds,
      relationCodes: re.relationCodes,
      categoryTypes: re.categoryTypes,
      filterRelationCodes: re.filterRelationCodes
    }
    const result = hierarchyService.buildRelationshipFilterParams(relationExtraSnapshot)
    return { ...filters, ...result }
  }

  /**
   * 构建关联过滤（association object 专用，完全元数据驱动）
   *
   * 与层级过滤不同，association 对象的 scope 不来自层级 parent，而来自:
   *   - source_bo_id / target_bo_id：从 entity scope 派生（trigger=entity_scope）
   *   - relation_code：关联类型（trigger=selected/effective）
   *   - category_types：虚拟分类（trigger=selected/effective）
   *
   * filter_mappings 中 trigger 含:
   *   - selected/effective: 关系树直接勾选
   *   - entity_scope:      从 source/target entity 的 scopeIds 派生
   *
   * 当 hierarchyTypes 未提供 filter_mappings 时，回退到 _buildRelationshipFilters 逻辑
   *
   * [FIX v3.18] 显式读取 relationExtra 嵌套属性：
   *   当 buildAssociationFilterParams 是非 reactive 纯函数（hierarchyService.js 模块）时，
   *   跨模块边界的 reactive proxy 深度追踪会丢失（Vue 3 已知行为）。
   *   显式在 computed 上下文中读取属性，让 Vue 把这些属性加入 computed 依赖集合，
   *   watch + computed 才能正确响应 Object.assign(scopeIds.relationExtra, {...}) 的变更。
   */
  function _buildAssociationFilters(filters) {
    // 显式读取（触发 Vue 3 响应式追踪）
    const re = scopeIds.relationExtra
    const relationExtraSnapshot = {
      relationIds: re.relationIds,
      relationCodes: re.relationCodes,
      categoryTypes: re.categoryTypes,
      filterRelationCodes: re.filterRelationCodes
    }
    const result = hierarchyService.buildAssociationFilterParams({
      levels: levels.value,
      scopeIds,
      relationExtra: relationExtraSnapshot
    })
    return { ...filters, ...result }
  }

  // ============================================================
  //  Scope 变更处理
  // ============================================================
  /**
   * 处理对象树范围变更
   *
   * 输入: RelationScopeTree emit 的 scope 对象，包含:
   *   boIds, relationCodes, categoryTypes,
   *   selectedDomainIds, effectiveDomainIds,
   *   selectedSubDomainIds, effectiveSubDomainIds,
   *   selectedServiceModuleIds, effectiveServiceModuleIds,
   *   annotationCategories, filterRelationCodes
   *
   * 映射到 scopeIds（按 objectTypes 动态生成键）:
   *   层级类型: scope[`selected{Type}Ids`], scope[`effective{Type}Ids`]
   *   业务对象: scope.boIds（补充逻辑，因 BO 的 selectedKey 为 selectedBusinessObjectIds）
   *   全局过滤: scope.annotationCategories → scopeIds.globalFilters.annotation_category
   *   关系过滤: scope.relationCodes/categoryTypes/filterRelationCodes → scopeIds.relationExtra
   */
  function handleScopeChange(scope, eventCtx = {}) {
    // [MOMP 通用化 2026-08-30] scopeAdapter.handleScopeChange 覆盖默认处理：
    //   页面把「树 emit 的键」映射成 scopeIds 的 selected/effective（默认分支只认
    //   archdata 的 selected*Ids/effective*Ids 约定）。语义只进 adapter、不进本通用逻辑。
    // [OM-UI-P0 2026-12-19] 第二参透传树视图上下文（如 activeScopeKey），旧调用零影响。
    if (config.scopeAdapter?.handleScopeChange) {
      return config.scopeAdapter.handleScopeChange(scope, {
        scopeIds,
        objectTypes,
        scopeKeys: allScopeKeys,
        activeScopeKey: eventCtx?.activeScopeKey,
        levels: levels.value,
        hierarchyService,
        scopeSource
      })
    }

    // [FIX 2026-08-07] 添加短字段名映射, 兼容 treeNodesToScope 返回的 { boIds, domainIds, ... } 格式
    //   RelationScopeTree 的 scope-change 事件使用短字段名, 而 URL scope 参数使用 selected*Ids 格式
    const typeToShortField = {
      domain: 'domainIds',
      sub_domain: 'subDomainIds',
      service_module: 'serviceModuleIds',
      business_object: 'boIds'
    }
    objectTypes.forEach(type => {
      if (hierarchyService.isHierarchyType(levels.value, type)) {
        const selectedKey = `selected${_pascalCase(type)}Ids`
        const effectiveKey = `effective${_pascalCase(type)}Ids`
        const shortKey = typeToShortField[type]
        scopeIds[type].selected = scope[selectedKey] || scope[shortKey] || []
        scopeIds[type].effective = scope[effectiveKey] || []
      }
    })

    const lastHierarchyType = objectTypes.filter(t => hierarchyService.isHierarchyType(levels.value, t) && !hierarchyService.isAssociation(levels.value, t)).pop()
    if (lastHierarchyType && scopeIds[lastHierarchyType]) {
      scopeIds[lastHierarchyType].selected =
        scopeIds[lastHierarchyType].selected.length > 0
          ? scopeIds[lastHierarchyType].selected
          : (scope.boIds || [])
    }

    scopeIds.globalFilters = {}
    if (scope.annotationCategories && scope.annotationCategories.length > 0) {
      scopeIds.globalFilters.annotation_category = scope.annotationCategories
    }

    // OSS handleBoCheck 不 emit relationCodes，RSS handleClassifierCheck 才 emit
    // relationCodes 为 null/undefined/空数组 → 设置为 [] → watch 触发
    const newRelationCodes = scope.relationCodes == null || scope.relationCodes.length === 0 ? [] : scope.relationCodes
    /**
     * [WARNING] 必须 mutate relationExtra 嵌套属性（而非替换整个对象引用）以触发 Vue 响应式
     * 错误写法：scopeIds.relationExtra = { ... }  // 替换引用会导致下游 computed (tabFilters)
     *                                              // 缓存旧值，因为下游的 buildAssociationFilterParams
     *                                              // 接收的 relationExtra 是旧对象引用，读取的是旧 relationIds。
     * 正确写法：Object.assign 触发深响应式
     */
    Object.assign(scopeIds.relationExtra, {
      relationCodes: newRelationCodes,
      relationIds: scope.relationIds || [],
      categoryTypes: scope.categoryTypes || [],
      filterRelationCodes: scope.filterRelationCodes || []
    })

    scopeSource.setBusinessObjectIds(scope.boIds || [])
    scopeSource.setRelationCodes(scope.relationCodes || [])
    scopeSource.setRelationIds(scope.relationIds || [])
  }

  function clearScope() {
    // [OM-UI-P0 2026-12-19] 按桶清空全部 scope 键（含视图模式新增 scopeKey），
    //   保留 globalFilters / relationExtra 两个特殊键的结构与解构约定。
    Object.keys(scopeIds).forEach(key => {
      if (key === 'globalFilters' || key === 'relationExtra') return
      const bucket = scopeIds[key]
      if (bucket && typeof bucket === 'object') {
        bucket.selected = []
        bucket.effective = []
      }
    })
    scopeIds.globalFilters = {}
    // [FIX v3.18] 必须 mutate 而非替换引用：
    // 替换 relationExtra 引用会导致下游 computed (tabFilters) 缓存旧值，
    // 因为 buildAssociationFilterParams / buildRelationshipFilterParams 接收的
    // relationExtra 是 reactive 旧对象引用，读到的 relationIds 是旧的。
    // 跟 handleScopeChange (line 452) 的 Object.assign 写法保持一致。
    Object.assign(scopeIds.relationExtra, {
      relationCodes: [],
      relationIds: [],
      categoryTypes: [],
      filterRelationCodes: []
    })
    scopeSource.clear()
  }

  function handleToolbarChange({ versionId }) {
    if (versionId) {
      const version = versionContext.versions.value.find(v => v.id === versionId)
      if (version) {
        versionContext.selectVersion(version)
      }
    } else {
      versionContext.selectVersion(null)
    }
    clearScope()
    activeTab.value = config.defaultTab || objectTypes[0]
  }

  // ============================================================
  //  Action 状态管理（导入 / 导出 / 图表 / 刷新）
  // ============================================================
  const importDialogVisible = ref(false)
  const exportDialogVisible = ref(false)
  const exportResult = ref(null)
  const refreshTrigger = ref(0)

  const actionsConfig = computed(() => ({
    import: { enabled: true, ...config.actions?.import },
    export: { enabled: true, ...config.actions?.export },
    chart: { enabled: true, require_filters: true, ...config.actions?.chart },
    refresh: { enabled: true, ...config.actions?.refresh }
  }))

  // [H15.3 FIX] 添加RBAC权限检查 (SAP风格 graceful degradation)
  // 全局导入/导出按钮允许导出，但跳过无权限的object_types (后端处理)
  // 前端按钮只要用户对至少一个object_type有权限就启用
  const authStore = useAuthStore()

  const canImport = computed(() => {
    if (actionsConfig.value.import.enabled === false) return false
    if (!disableVersionContext && !versionContext.selectedVersionId.value) return false
    if (!objectTypes || objectTypes.length === 0) return false
    // 至少一个object_type有import权限就启用
    return objectTypes.some(type => can('import', { objectType: type, authStore }))
  })

  const canExport = computed(() => {
    if (actionsConfig.value.export.enabled === false) return false
    if (!disableVersionContext && !versionContext.selectedVersionId.value) return false
    if (!objectTypes || objectTypes.length === 0) return false
    // 至少一个object_type有export权限就启用
    return objectTypes.some(type => can('export', { objectType: type, authStore }))
  })
  const canShowChart = computed(() => {
    if (actionsConfig.value.chart.enabled === false) return false
    if (!disableVersionContext && !versionContext.selectedVersionId.value) return false
    if (actionsConfig.value.chart.require_filters === false) return true
    return hasScopeSelection.value
  })
  const canRefresh = computed(() =>
    actionsConfig.value.refresh.enabled !== false && (disableVersionContext || !!versionContext.selectedVersionId.value)
  )

  const importContext = computed(() => ({
    version_id: disableVersionContext ? null : versionContext.selectedVersionId.value,
    product_id: disableVersionContext ? null : versionContext.selectedProductId.value
  }))

  const baseFilters = computed(() => {
    const f = {}
    if (disableVersionContext) return f
    if (versionContext.selectedVersionId.value) f.version_id = versionContext.selectedVersionId.value
    if (versionContext.selectedProductId.value) f.product_id = versionContext.selectedProductId.value
    return f
  })

  const exportFilters = computed(() => {
    const f = { ...baseFilters.value }

    for (const type of objectTypes) {
      if (!hierarchyService.isHierarchyType(levels.value, type)) continue
      const scope = scopeIds[type]
      if (!scope) continue
      const ids = scope.selected.length > 0
        ? [...scope.selected]
        : scope.effective.length > 0
          ? [...scope.effective]
          : []
      if (ids.length > 0) {
        f[`${type}_id`] = ids
      }
    }

    Object.keys(scopeIds.globalFilters).forEach(key => {
      const val = scopeIds.globalFilters[key]
      if (Array.isArray(val) && val.length > 0) {
        f[key] = val
      }
    })

    const extra = scopeIds.relationExtra
    // [FIX] 优先使用 relationIds（精确 ID 过滤）：当 relationIds 已设置时，跳过 relation_codes
    // 避免后端 AND 语义（id__in AND relation_code__in）把 relation_code 为空的跨域记录（id=29）错误排除。
    // relationIds 已是精确的 ID 列表（包含 INTERNAL + CROSS_BOUNDARY），无需再用 code 二次过滤。
    const hasRelationIds = (extra.relationIds?.length || 0) > 0
    if (!hasRelationIds) {
      let relationCodes = [...(extra.relationCodes || [])]
      if (extra.filterRelationCodes?.length > 0) {
        if (relationCodes.length > 0) {
          relationCodes = relationCodes.filter(r => extra.filterRelationCodes.includes(r))
        } else {
          relationCodes = [...extra.filterRelationCodes]
        }
      }
      if (relationCodes.length > 0) {
        f.relation_codes = relationCodes
      }
    }
    if (extra.categoryTypes?.length > 0) {
      f.category_types = [...extra.categoryTypes]
    }

    return f
  })

  const exportContext = computed(() => ({
    objectType: activeTab.value,
    filters: combinedFilters.value,
    objectTypes: objectTypes.filter(t => t !== 'relationship')
  }))

  // [任务B 2026-06-29] 导出对话框可选类型: 在原 objectTypes 基础上额外暴露 annotation
  //   - annotation 不作为页面 Tab (ArchDataManagement.vue objectTypes 不含 annotation)
  //   - 仅在导出对话框作为可勾选类型, 默认不勾选 (ExportDialog defaultUnselectedTypes)
  //   - relationship 也出现在导出对话框, 默认不勾选
  //   - 后端 manage_api.py 已种入 annotation:export 权限, export_import_api.py 走 selected_types 路径
  const exportObjectTypes = computed(() => {
    const base = [...objectTypes]
    if (!base.includes('annotation')) {
      base.push('annotation')
    }
    return base
  })

  const objectTypeLabels = computed(() => {
    const labels = {}
    for (const type of objectTypes) {
      if (type === 'relationship') {
        labels[type] = hierarchyService.getLabel(levels.value, type) || '关系'
      } else {
        labels[type] = hierarchyService.getLabel(levels.value, type) || type
      }
    }
    // annotation 不在 objectTypes 内, 单独补标签 (schema name = "备注信息")
    if (!labels['annotation']) {
      labels['annotation'] = '备注信息'
    }
    return labels
  })

  function handleGlobalAction(action) {
    switch (action) {
      case 'import':
        importDialogVisible.value = true
        break
      case 'export':
        exportDialogVisible.value = true
        break
      case 'chart':
        return handleShowChart()
      case 'refresh':
        if (coordinator) {
          coordinator.refreshAll()
        } else {
          refreshTrigger.value++
        }
        break
    }
  }

  function handleShowChart() {
    // 在跳转图表前快照当前状态, 以便返回时恢复
    saveStateForDiagram()

    // 映射层级类型 -> chart app fetchPreviewData 期望的 hierarchyFilter 字段名
    // fetchPreviewData 期望键: domain_id / sub_domain_id / service_module_id / business_object_id (数组)
    const typeToFieldMap = {
      domain: 'domain_id',
      sub_domain: 'sub_domain_id',
      service_module: 'service_module_id',
      business_object: 'business_object_id'
    }

    // 基于 scopeIds 重新构建 hierarchyFilter（不再直接透传 combinedFilters，
    // 因为 combinedFilters 的键是 `${parentType}_id__in`（逗号拼接字符串），
    // 与 chart app 期望的 `*_id`（数组）格式不一致）
    const hierarchyFilter = {}
    objectTypes.forEach(type => {
      const fieldName = typeToFieldMap[type]
      if (!fieldName) return

      const scope = scopeIds[type]
      if (!scope) return

      // 优先使用 selected（用户在树上直接勾选），其次 effective（树计算的可见范围）
      // [FIX 2026-08-14] 剥离树节点 ID 前缀 (d_/s_/sm_/bo_) 归一化为纯数字,
      //   防止 prefixed ID 进入 chartData.hierarchyFilter → preview 请求 → 后端 500
      const ids = scope.selected.length > 0
        ? [...scope.selected].map(stripIdPrefix)
        : scope.effective.length > 0
          ? [...scope.effective].map(stripIdPrefix)
          : []

      if (ids.length > 0) {
        hierarchyFilter[fieldName] = ids
      }
    })

    const chartData = {
      versionId: versionContext.selectedVersionId.value,
      productId: versionContext.selectedProductId.value,
      hierarchyFilter
    }

    // 保留 selectedXxxIds 字段以兼容 chart app 可能的直接读取
    objectTypes.forEach(type => {
      if (scopeIds[type] && scopeIds[type].selected.length > 0) {
        chartData[`selected${_pascalCase(type)}Ids`] = [...scopeIds[type].selected]
      }
    })

    // 关系类型过滤：chart app 的 initFromArchDataManager 期望字段名 relationTypeFilter
    const relationExtra = scopeIds.relationExtra || {}
    const relationCodesForChart = relationExtra.relationCodes?.length > 0
      ? [...relationExtra.relationCodes]
      : relationExtra.filterRelationCodes?.length > 0
        ? [...relationExtra.filterRelationCodes]
        : []

    if (relationCodesForChart.length > 0) {
      chartData.relationTypeFilter = relationCodesForChart
    }

    // [V1.2.9 修复] 传递 relationIds（精确关系记录 IDs）和 categoryTypes
    // 之前只传 relationTypeFilter（关系类型 codes），导致图表页 findNodeIdsForCodes 过度匹配：
    //   只要节点的 relationCodes 数组包含任意匹配 code，整个节点就被选中
    // 现在传 relationIds，图表页用反向匹配（节点的 relationIds 与传入的有交集才选中），
    //   精确还原用户在架构管理页的关系范围选择
    if (relationExtra.relationIds?.length > 0) {
      chartData.relationIds = [...relationExtra.relationIds]
    }
    if (relationExtra.categoryTypes?.length > 0) {
      chartData.relationCategoryTypes = [...relationExtra.categoryTypes]
    }

    return chartData
  }

  // 架构管理 → 图表展示 → 返回 状态持久化
  // 跳转前快照到 sessionStorage, 返回时由调用方读取并恢复 (避免 SPA 卸载导致 in-memory state 全部丢失)
  const STATE_RESTORE_KEY = stateRestoreKey

  function saveStateForDiagram() {
    try {
      const state = {
        activeTab: activeTab.value,
        // [v32-FIX] 显式保存产品/版本 ID，避免 restore 时依赖单例 sessionStorage 异步恢复
        //   versionContext 是单例，tab 切回场景下 refs 保留，但 F5 刷新后 restoreContext() 是异步的，
        //   onMounted 时 selectedVersionId 仍为 null，导致 v-if 不渲染树，restore 的 scopeIds 无法应用
        versionId: disableVersionContext ? null : versionContext.selectedVersionId.value,
        productId: disableVersionContext ? null : versionContext.selectedProductId.value,
        scopeIds: {},
        tabFilters: JSON.parse(JSON.stringify(tabFilters.value || {})),
        initialBoIds: [],
        initialRelationCodes: [],
        savedAt: Date.now()
      }

      Object.keys(scopeIds).forEach(key => {
        if (key === 'globalFilters') return
        if (key === 'relationExtra') {
          state.scopeIds[key] = JSON.parse(JSON.stringify(scopeIds[key] || {}))
          return
        }
        const scope = scopeIds[key]
        if (scope) {
          state.scopeIds[key] = {
            selected: [...(scope.selected || [])],
            effective: [...(scope.effective || [])]
          }
        }
      })

      // 树的初始勾选 (驱动 ObjectScopeSection / RelationScopeSection 第一次挂载)
      const boScope = scopeIds.business_object
      if (boScope?.selected?.length) {
        state.initialBoIds = [...boScope.selected]
      }
      const relExtra = scopeIds.relationExtra
      if (relExtra?.relationCodes?.length) {
        state.initialRelationCodes = [...relExtra.relationCodes]
      }

      sessionStorage.setItem(STATE_RESTORE_KEY, JSON.stringify(state))
    } catch (e) {
      console.warn('[useMultiObjectPage] Failed to save state for diagram:', e)
    }
  }

  function restoreStateFromDiagram(options = {}) {
    // [FIX 2026-06-25] 根因修复：URL 携带 productId/versionId 时跳过版本上下文恢复
    //   防止陈旧 sessionStorage 快照覆盖 URL 参数（导致 landing 跳转后版本丢失）
    const { skipVersionRestore = false } = options
    try {
      const stored = sessionStorage.getItem(STATE_RESTORE_KEY)
      const flag = sessionStorage.getItem('returningFromDiagram')
      // [FIX v3.19] 任何时候 sessionStorage 有快照都尝试恢复 (不再严格依赖 flag)
      //   触发场景: 1) router beforeEach 离开时设的 flag 2) F5 刷新后快照仍在
      //   snapshot 由 onBeforeRouteLeave 维护, 不需要 flag 也能正确工作
      // 清理 flag, 防止重复触发 (snapshot 本身保留供下次使用)
      if (flag === 'true') {
        sessionStorage.removeItem('returningFromDiagram')
      }
      if (!stored) return false

      const state = JSON.parse(stored)
      if (!state || typeof state !== 'object') return false

      // [FIX v3.19] 过期保护: snapshot 超过 1 小时不算, 避免冷数据恢复导致状态混乱
      const SAVED_TTL_MS = 60 * 60 * 1000
      if (state.savedAt && (Date.now() - state.savedAt) > SAVED_TTL_MS) {
        sessionStorage.removeItem(STATE_RESTORE_KEY)
        return false
      }

      // [v32-FIX] 先恢复版本上下文，确保 v-if="selectedVersionId" 立即为 true，树能渲染
      //   然后再恢复 scopeIds/initialBoIds/initialRelationCodes 到树上
      // [FIX 2026-06-25] skipVersionRestore=true 时跳过版本上下文恢复（URL 优先场景）
      // [MOMP 通用化 2026-08-30] disableVersionContext=true 时强制跳过版本上下文恢复
      if (!skipVersionRestore && !disableVersionContext) {
        if (state.versionId != null) {
          versionContext.selectedVersionId.value = state.versionId
        }
        if (state.productId != null) {
          versionContext.selectedProductId.value = state.productId
        }
      }

      if (state.activeTab && tabs.value.find(t => t.name === state.activeTab)) {
        activeTab.value = state.activeTab
      }

      if (state.scopeIds) {
        Object.keys(state.scopeIds).forEach(key => {
          if (key === 'relationExtra') {
            if (scopeIds.relationExtra) {
              Object.assign(scopeIds.relationExtra, state.scopeIds[key] || {})
            }
            return
          }
          if (scopeIds[key]) {
            scopeIds[key].selected = [...(state.scopeIds[key].selected || [])]
            scopeIds[key].effective = [...(state.scopeIds[key].effective || [])]
          }
        })
      }

      if (state.tabFilters && typeof state.tabFilters === 'object') {
        // [FIX 2026-09-04] tabFilters 是 computed (L267), 不能 .value= 赋值, 否则
        //   [Vue warn] Write operation failed: computed value is readonly.
        //   语义: tabFilters 由 scopeIds 关系派生, scopeIds.restore (L884-897) 后
        //   显式 watchers (L278-287) 会 tabFiltersVersion.value++ 触发重算.
        //   这里显式 bump 兜底, 确保 restore 后首次读 tabFilters 即拿到新值.
        tabFiltersVersion.value++
      }

      // 返回 initialBoIds / initialRelationCodes 供调用方驱动树的重新挂载
      const restored = {
        initialBoIds: [...(state.initialBoIds || [])],
        initialRelationCodes: [...(state.initialRelationCodes || [])]
      }

      // [v39.7-FIX] 修复第二次切回管理页状态被清空的问题
      // 之前: sessionStorage.removeItem(STATE_RESTORE_KEY) 第一次 restore 就清掉数据
      //   → 第二次从 chart 返回时 flag 被 router/chart 重新设置, 但数据已丢失, 状态变空
      // 之后: 保留数据, 配合 onBeforeRouteLeave 每次离开都重新 saveStateForDiagram
      //   → 数据始终是最新快照, 多次 restore 都能拿到正确状态
      //   → 数据会在下次 saveStateForDiagram 时被覆盖, 或在用户主动 clear 时清掉
      return restored
    } catch (e) {
      console.warn('[useMultiObjectPage] Failed to restore state from diagram:', e)
      return false
    }
  }

  function handleImportSuccess() {
    importDialogVisible.value = false
    if (coordinator) {
      coordinator.refreshAll()
    } else {
      refreshTrigger.value++
    }
  }

  function handleExportSuccess() {
    exportDialogVisible.value = false
  }

  // [E2E] dev 环境暴露给 e2e 测试
  if (typeof window !== 'undefined' && import.meta.env?.DEV) {
    // [FIX 2026-09-06] 之前整对象替换会抹掉同轮 setup 里先注册的键
    //   (如 MultiObjectManagementPage L354 的 __archPage.forceChartMode debug 钩子),
    //   改为合并保留既有键, 后注册者仍可覆盖同名。
    window.__archPage = { ...(window.__archPage || {}), objectTypes, activeTab, tabs, versionContext, filterFlow, contextSource, scopeSource, scopeIds, hasScopeSelection, combinedFilters, tabFilters, scopeFilterKeys, handleScopeChange, clearScope, handleToolbarChange, saveStateForDiagram, restoreStateFromDiagram, handleShowChart,
      // [E2E 2026-08-08] 直接设置 scope (替代 enableChartButton 的 10 次轮询)
      setScope: (domainId, versionId) => {
        if (scopeIds?.domain) {
          scopeIds.domain.selected = [domainId]
          scopeIds.domain.effective = [domainId]
        }
        if (versionContext?.selectedVersionId) {
          versionContext.selectedVersionId.value = versionId
        }
      }
    }
  }

  return {
    objectTypes,
    activeTab,
    tabs,
    versionContext,
    disableVersionContext,
    filterFlow,
    contextSource,
    scopeSource,
    scopeIds,
    hasScopeSelection,
    combinedFilters,
    tabFilters,
    scopeFilterKeys,
    metaObjectRef,
    handleScopeChange,
    clearScope,
    handleToolbarChange,
    importDialogVisible,
    exportDialogVisible,
    exportResult,
    refreshTrigger,
    canImport,
    canExport,
    canShowChart,
    canRefresh,
    handleGlobalAction,
    handleShowChart,
    saveStateForDiagram,
    restoreStateFromDiagram,
    handleImportSuccess,
    handleExportSuccess,
    importContext,
    exportContext,
    exportObjectTypes,
    objectTypeLabels,
    baseFilters,
    exportFilters
  }
}

function _pascalCase(str) {
  return str
    .split('_')
    .map(part => part.charAt(0).toUpperCase() + part.slice(1))
    .join('')
}