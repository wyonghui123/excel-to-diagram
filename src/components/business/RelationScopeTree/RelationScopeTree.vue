<template>
  <div
    class="relation-scope-tree"
    :class="{
      'rst-active-object': objectExpanded,
      'rst-active-relation': relationExpanded,
      'rst-active-filter': filterExpanded,
      'rst-active-layout': layoutExpanded
    }"
  >
    <!-- [窄屏分组切换 · P0 2026-10-18] 把 4 个 CollapsiblePanel 收成一行 tab。
         为什么值得做（窄屏实测，原文「树只剩 2~3 行」）：
           原 chrome = 28(×让位) + 48(对象hdr) + 40(搜索) + 32(工具行)
                      + 48(关系hdr) + 48(过滤hdr) = 244px，树只剩 ~127px ≈ 2.7 行；
           收成 tab 后 chrome = 28 + 40(tab行) + 40 + 32 = 140px
                      ⇒ 树 ~231px ≈ 5.8 行，2.1×。
         为什么用「常驻 DOM + CSS 隐藏」而不是 v-if + matchMedia：
           与 MasterDetailLayout 的 __scrim 同一手法 —— 不引入
           第二套断点状态（避免 JS 判定与媒体查询不同步导致标题和 tab 同时消失），
           桌面端 display:none 不占位、不拦截点击，DOM 差异仅一个空 div。
         规范依据：Material Design 3 Lists「Layouts under 600dp wide may fill the
           screen with a single level of content hierarchy」—— 同一时刻只展开一层；
           现有 handleXxxToggle 本就是互斥语义，tab 只是把它显性化。 -->
    <div class="rst-narrow-tabs">
      <button
        class="rst-narrow-tab"
        :class="{ 'is-active': objectExpanded }"
        type="button"
        @click="handleObjectToggle(true)"
      >
        对象范围
        <span v-if="selectedBoCount" class="rst-narrow-tab-badge">{{ selectedBoCount }}</span>
      </button>
      <button
        class="rst-narrow-tab"
        :class="{ 'is-active': relationExpanded }"
        type="button"
        @click="handleRelationToggle(true)"
      >
        关系范围
        <span v-if="relationCodesCount" class="rst-narrow-tab-badge">{{ relationCodesCount }}</span>
      </button>
      <button
        v-if="injectedViewMode !== 'chart'"
        class="rst-narrow-tab"
        :class="{ 'is-active': filterExpanded }"
        type="button"
        @click="handleFilterToggle(true)"
      >
        过滤条件
        <span v-if="hasActiveFilter" class="rst-narrow-tab-dot" />
      </button>
      <button
        v-if="hasChartData"
        class="rst-narrow-tab"
        :class="{ 'is-active': layoutExpanded }"
        type="button"
        @click="handleLayoutToggle(true)"
      >
        图表设置
      </button>
    </div>

    <CollapsiblePanel
      title="对象范围"
      :badge="selectedBoCount"
      :badge-label="'对象'"
      :default-expanded="objectExpanded"
      :height-full="false"
      class="rst-panel-object"
      @toggle="handleObjectToggle"
    >
      <ObjectScopeSection
        ref="objectScopeRef"
        :version-id="versionId"
        :show-search="showSearch"
        :initial-bo-ids="initialBoIds"
        :scope-ids="scopeIds"
        :key="1"
        @scope-change="handleObjectScopeChange"
        @load="handleTreeLoad"
      />
    </CollapsiblePanel>

    <CollapsiblePanel
      title="关系范围"
      :badge="relationCodesCount"
      :badge-label="'关系'"
      :default-expanded="relationExpanded"
      :height-full="false"
      class="rst-panel-relation"
      @toggle="handleRelationToggle"
    >
      <RelationScopeSection
        ref="relationScopeRef"
        :version-id="versionId"
        :selected-bo-ids="selectedBoIds"
        :selected-domain-ids="selectedDomainIds"
        :selected-sub-domain-ids="selectedSubDomainIds"
        :selected-service-module-ids="selectedServiceModuleIds"
        :stale="relationStale"
        :scope-ids="scopeIds"
        :initial-relation-codes="initialRelationCodes"
        :relation-codes-clear-trigger="relationCodesClearTrigger"
        @scope-change="handleRelationScopeChange"
        @load="handleRelationLoad"
      />
    </CollapsiblePanel>

    <CollapsiblePanel
      v-if="injectedViewMode !== 'chart'"
      title="过滤条件"
      :default-expanded="filterExpanded"
      :height-full="false"
      class="rst-panel-filter"
      @toggle="handleFilterToggle"
    >
      <template #badge>
        <span v-if="hasActiveFilter" class="filter-badge-text">
          {{ filterBoCount }} 对象 · {{ filterRelationCount }} 关系
        </span>
      </template>
      <RelationFilterSection
        ref="filterSectionRef"
        :version-id="versionId"
        :relation-disabled="filterDisabled"
        @filter-change="handleFilterChange"
      />
    </CollapsiblePanel>

    <CollapsiblePanel
      v-if="hasChartData"
      title="图表设置"
      :default-expanded="layoutExpanded"
      :height-full="false"
      class="rst-panel-layout"
      @toggle="handleLayoutToggle"
    >
      <LayoutControlPanel
        v-if="injectedChartConfig"
        :containers="diagramConfigStore.chartDataSnapshot.containers"
        :domain-products="diagramConfigStore.chartDataSnapshot.domainProducts"
        :links="diagramConfigStore.chartDataSnapshot.links"
        :chart-type="injectedChartConfig.chartType"
        :model-value="injectedChartConfig.layoutControl"
        :color-mapping="diagramConfigStore.chartDataSnapshot.groupColorMap"
        @update:model-value="handleLayoutControlUpdate"
      />
    </CollapsiblePanel>
  </div>
</template>

<script setup>
import { ref, computed, watch, inject, onMounted, onUnmounted, nextTick, shallowRef } from 'vue'
import { boService } from '@/services/meta/boService'
import EnumService from '@/services/meta/enumService'
import { useScopeFilterSource } from '@/composables/filterSources/useScopeFilterSource'
import ObjectScopeSection from './ObjectScopeSection.vue'
import RelationScopeSection from './RelationScopeSection.vue'
import RelationFilterSection from './RelationFilterSection.vue'
import CollapsiblePanel from '@/components/ui/CollapsiblePanel/CollapsiblePanel.vue'
import LayoutControlPanel from '@/platform/diagram/ui/LayoutControlPanel.vue'
import { useDiagramConfigStore } from '@/platform/diagram/diagramConfigStore'
import { createTrace } from '@/utils/trace'

const props = defineProps({
  versionId: {
    type: Number,
    required: true
  },
  showSearch: {
    type: Boolean,
    default: true
  },
  defaultExpandAll: {
    type: Boolean,
    default: false
  },
  initialBoIds: {
    type: Array,
    default: () => []
  },
  initialRelationCodes: {
    type: Array,
    default: () => []
  },
  filterDisabled: {
    type: Boolean,
    default: false
  },
  scopeIds: {
    type: Object,
    default: () => ({})
  }
})

const emit = defineEmits(['scope-change', 'load'])
const trace = createTrace('RelationScopeTree')

const objectScopeRef = ref(null)
const relationScopeRef = ref(null)
const filterSectionRef = ref(null)
const coordinator = inject('refreshCoordinator', null)
// [布局设置 sidebar 整合] inject chartConfig (由 ArchDataManagement provide)
//   用于 LayoutControlPanel 的 :model-value 和 @update:model-value
//   组件树: ArchDataManagement → MultiObjectManagementPage → RelationScopeTree
const injectedChartConfig = inject('chartConfig', null)
// [布局设置 sidebar 整合] inject viewMode (由 MultiObjectManagementPage provide)
//   用于 hasChartData 判断 (仅 chart 视图显示布局 panel)
const injectedViewMode = inject('mompViewMode', ref('chart'))

// [布局设置 sidebar 整合] diagramConfigStore — 读取 chartDataSnapshot + 同步 layoutPanelExpanded
const diagramConfigStore = useDiagramConfigStore()

// [LAYOUT-SYNC 2026-08-20] 图表设置面板(LayoutControlPanel)发出 update:model-value 时的处理.
//   根因: 之前只 Object.assign 改 injectedChartConfig.layoutControl, 而图表渲染 watch 的是
//   configStore.layoutControlConfig → store 感知不到折叠/展开变更 → 面板展开分组图表无反应.
//   修复: 写回 chartConfig.layoutControl 后, 同步调用 updateLayoutControlConfig 触发图表重渲染
//   (与 EmbeddedChartView.syncLayoutControlFromDiagramData 的 store 同步一致).
function handleLayoutControlUpdate(v) {
  if (injectedChartConfig && injectedChartConfig.layoutControl) {
    Object.assign(injectedChartConfig.layoutControl, v)
    diagramConfigStore.updateLayoutControlConfig(injectedChartConfig.layoutControl)
  }
}
// [FIX] 从图表返回时 (initialRelationCodes 或 scopeIds.relationExtra.relationCodes 非空)
//       自动展开关系范围面板, 让用户能直观看到已恢复的勾选
const _hasInitialRelCodes = () => {
  if (Array.isArray(props.initialRelationCodes) && props.initialRelationCodes.length > 0) return true
  if (Array.isArray(props.scopeIds?.relationExtra?.relationCodes) && props.scopeIds.relationExtra.relationCodes.length > 0) return true
  return false
}
// [FIX 2026-08-15] 互斥初始化: 4 面板同一时刻只展开一个 (handleXxxToggle 都做互斥).
//   之前 objectExpanded 恒为 true, 若关系范围从 chart 恢复 (relationCodes 非空) 时关系面板
//   自动展开但对象面板未收起 → 根容器同时带 rst-active-object + rst-active-relation →
//   两面板 flex:1 1 0 平分侧栏 → 关系面板只占一半高度、横条落在侧栏中间, 视觉上像"半展开态".
//   现按 _hasInitialRelCodes() 决定默认展开对象面板还是关系面板, 保证互斥.
const objectExpanded = ref(!_hasInitialRelCodes())
const relationExpanded = ref(_hasInitialRelCodes())
const filterExpanded = ref(false)
// [布局设置 sidebar 整合] 第 4 panel: 布局设置
const layoutExpanded = ref(false)
// [布局设置 sidebar 整合] 仅 chart 视图且有渲染数据时显示布局 panel
const hasChartData = computed(() => {
  return injectedViewMode.value === 'chart' &&
    diagramConfigStore.chartDataSnapshot.containers.length > 0
})

// [布局设置 sidebar 整合] chart → list 切换时自动收起布局 panel
watch(hasChartData, (val) => {
  if (!val && layoutExpanded.value) {
    layoutExpanded.value = false
    diagramConfigStore.setLayoutPanelExpanded(false)
    // [窄屏 tab · 2026-10-18] 收起布局 panel 后必须补一个展开项, 否则四个 panel 全折叠。
      //   桌面端这只是「回到全折叠」的可接受静止态(用户点任一 header 即可展开);
      //   窄屏端 header 已被 tab 行替代而隐藏, 全折叠 = 空面板且**无任何入口可展开**,
      //   是无法自救的死角。故统一兜底展开对象范围(4 个 panel 本就是互斥单选,
      //   "什么都不选" 是退化状态, 兜底到第一项与 radio 组的常规处理一致)。
    if (!objectExpanded.value && !relationExpanded.value && !filterExpanded.value) {
      objectExpanded.value = true
    }
  }
})

// [布局设置 sidebar 整合] 外部修改 store.layoutPanelExpanded 时同步本地状态
watch(() => diagramConfigStore.layoutPanelExpanded, (val) => {
  if (val !== layoutExpanded.value) {
    layoutExpanded.value = val
  }
})

// [FIX] 监听 initialRelationCodes / scopeIds.relationExtra 变化, 动态展开关系范围面板
// 场景: chart app 返回时, 父级 restore 流程异步更新 props, 初始 _hasInitialRelCodes() 是 false
//       后续 props 同步进来时, 需要重新判断并展开
// [FIX 2026-08-15] 展开关系面板时同步收起其他面板 (互斥), 避免双面板平分侧栏的"半展开"观感.
// [FIX 2026-08-16] 用户主动交互后不再自动展开关系面板:
//   场景: 在对象范围选择数据时, loadRelationships/勾选回写会临时写入 relationCodes,
//   触发本 watch 自动展开关系面板 (用户投诉"选择对象后关系范围自动展开").
//   一旦用户手动切换面板或修改范围, 面板状态完全交给用户, 不再自动跳转.
//   restore 路径不受影响: ObjectScopeSection 在 setCheckedKeys 时 guard 抑制 emit,
//   restore 不触发 handleObjectScopeChange, flag 保持 false, 自动展开仍生效.
let userToggledPanel = false
watch(
  () => [props.initialRelationCodes, props.scopeIds?.relationExtra?.relationCodes],
  ([codes1, codes2]) => {
    const has = (Array.isArray(codes1) && codes1.length > 0) ||
                (Array.isArray(codes2) && codes2.length > 0)
    if (has && !relationExpanded.value && !userToggledPanel) {
      objectExpanded.value = false
      filterExpanded.value = false
      layoutExpanded.value = false
      relationExpanded.value = true
      trace.log('autoExpand→relPanel', { codes1: codes1?.length, codes2: codes2?.length })
    }
  },
  { immediate: true, deep: true }
)

const selectedAnnotationCategories = ref([])
const selectedFilterRelationCodes = ref([])
const localSelectedBoCount = ref(0)

function handleObjectToggle(expanded) {
  userToggledPanel = true  // [FIX 2026-08-16] 用户手动切换面板 → 停止自动展开
  objectExpanded.value = expanded
  if (expanded) {
    relationExpanded.value = false
    filterExpanded.value = false
    layoutExpanded.value = false
  }
}

function handleRelationToggle(expanded) {
  userToggledPanel = true  // [FIX 2026-08-16]
  relationExpanded.value = expanded
  if (expanded) {
    objectExpanded.value = false
    filterExpanded.value = false
    layoutExpanded.value = false
    if (relationStale.value) {
      scheduleAutoLoad()
    }
  }
}

function handleFilterToggle(expanded) {
  userToggledPanel = true  // [FIX 2026-08-16]
  filterExpanded.value = expanded
  if (expanded) {
    objectExpanded.value = false
    relationExpanded.value = false
    layoutExpanded.value = false
  }
}

// [布局设置 sidebar 整合] 第 4 panel toggle — 参与 4-panel 互斥, 同步 store
function handleLayoutToggle(expanded) {
  userToggledPanel = true  // [FIX 2026-08-16]
  layoutExpanded.value = expanded
  if (expanded) {
    objectExpanded.value = false
    relationExpanded.value = false
    filterExpanded.value = false
  }
  diagramConfigStore.setLayoutPanelExpanded(expanded)
}

const metaObject = inject('metaObject', ref(null))

const scopeSource = useScopeFilterSource({
  id: 'relation-scope',
  label: 'RelationScope',
  metaObject
})

const selectedBoIds = scopeSource.selectedBoIds
const selectedRelationCodes = scopeSource.selectedRelationCodes
const selectedRelationIds = scopeSource.selectedRelationIds
const selectedDomainIds = shallowRef([])
const selectedSubDomainIds = shallowRef([])
const selectedServiceModuleIds = shallowRef([])
const relationStale = ref(false)
const relationCodesClearTrigger = ref(0)  // OSS 变更时切换，触发 RelationScopeSection 清空 preservedCheckedKeys
// [v32-FIX] 一次性标志：首次 OSS change 后如果 relationCodes 是从 chart 恢复的，跳过清空保护 restore；
//   之后再改 OSS 则正常清空 RSS。避免 restoredCodes 检查因 codes 从未被清空而永久跳过清空。
const _restoreProtectionConsumed = ref(false)
const treeData = shallowRef([])

const hierarchyMap = computed(() => {
  if (!treeData.value || treeData.value.length === 0) return {}

  const map = {}
  function walk(nodes, domainId, subDomainId, serviceModuleId) {
    if (!nodes) return
    for (const node of nodes) {
      // [FIX 2026-06-30] 用 originalId (数字) 作 key/value, 与 selectedXxxIds 类型对齐
      //   之前用 node.id (字符串如 'd_1'), 导致 effective ids 推导永远查不到
      const oid = node.originalId
      if (oid == null) continue
      if (node.type === 'domain') {
        map[oid] = { domainId: oid }
        walk(node.children, oid, null)
      } else if (node.type === 'sub_domain') {
        map[oid] = { domainId, subDomainId: oid }
        walk(node.children, domainId, oid)
      } else if (node.type === 'service_module') {
        map[oid] = { domainId, subDomainId, serviceModuleId: oid }
        walk(node.children, domainId, subDomainId, oid)
      } else if (node.type === 'business_object') {
        map[oid] = { domainId, subDomainId, serviceModuleId }
        walk(node.children, domainId, subDomainId, serviceModuleId)
      }
    }
  }
  walk(treeData.value)
  return map
})

const effectiveDomainIds = computed(() => {
  const ids = new Set([...selectedDomainIds.value])
  for (const id of selectedSubDomainIds.value) {
    const info = hierarchyMap.value[id]
    if (info?.domainId != null) ids.add(info.domainId)
  }
  for (const id of selectedServiceModuleIds.value) {
    const info = hierarchyMap.value[id]
    if (info?.domainId != null) ids.add(info.domainId)
  }
  return [...ids]
})

const effectiveSubDomainIds = computed(() => {
  const ids = new Set([...selectedSubDomainIds.value])
  for (const id of selectedServiceModuleIds.value) {
    const info = hierarchyMap.value[id]
    if (info?.subDomainId != null) ids.add(info.subDomainId)
  }
  return [...ids]
})

const effectiveServiceModuleIds = computed(() => {
  const ids = new Set([...selectedServiceModuleIds.value])
  for (const id of selectedBoIds.value) {
    const info = hierarchyMap.value[id]
    if (info?.serviceModuleId != null) ids.add(info.serviceModuleId)
  }
  return [...ids]
})

// 关键修复 v39: 扁平化所有受选源 (boIds + domainIds + subDomainIds + serviceModuleIds) 影响的 BO id 列表
//   关系: domain ⊃ sub_domain ⊃ service_module ⊃ business_object
//   注: hierarchyMap 只存 id→{domainId,subDomainId,serviceModuleId}, 不存 boIdsBySm
//   修复需要先在 load 时 query BO list, 构建 boIdsBySm 反向索引
const allBusinessObjects = shallowRef([])

// 用 treeData 反向构建: service_module_id → bo_count (用 child_count, 不是实际 bo id 列表)
// [BUG-V033 修复 2026-06-29] 改用 service_module.child_count 聚合, 不再依赖 treeData 中的 BO 节点
// 根因: buildHierarchyTree 不展开 BO children (避免 500 cap), treeData 中没有 type=business_object 节点,
//       原 boIdsBySm 永远为空, 选 1 SM (58 BO) → flattenSelectedBoIds 空 → 兜底返回 1
// 修复: 从 treeData 提取每个 SM 节点的 child_count, 实现"SM id → BO 数"映射
//       flattenSelectedBoIds 返回 SM id (不展开为具体 bo id, 因为没有 id 列表; 但 chip 关心的是 count)
const smChildCount = computed(() => {
  if (!treeData.value || treeData.value.length === 0) return new Map()
  const map = new Map()
  function walk(nodes) {
    if (!nodes) return
    for (const n of nodes) {
      if (n.type === 'service_module') {
        // [BUG-V033] 优先用 SM 节点的 child_count (由 BUG-V028 修复保证正确)
        const cnt = n.count || 0
        if (cnt > 0) map.set(n.originalId || n.id, cnt)
      }
      if (n.children) walk(n.children)
    }
  }
  walk(treeData.value)
  return map
})

// 扁平展开所有受影响的 BO id (实际返回 Set of SM id + bo id, chip 只关心 size)
// [BUG-V033 修复] 选 SM 时, 累加 child_count 作为该 SM 的"等效 BO 数"贡献
const flattenSelectedBoIds = computed(() => {
  const result = new Set()
  // 直接选的 BO
  for (const id of selectedBoIds.value) result.add(id)
  // 选的 service_module
  for (const smId of selectedServiceModuleIds.value) {
    const cnt = smChildCount.value.get(smId) || 0
    if (cnt > 0) {
      // 用 SM id + 虚拟 placeholder 模拟 BO 数 (chip 只关心 size)
      for (let i = 0; i < cnt; i++) result.add(`__sm_${smId}_${i}__`)
    }
  }
  // 选的 sub_domain
  for (const sdId of selectedSubDomainIds.value) {
    const info = hierarchyMap.value[sdId]
    if (!info) continue
    walkSubDomain(info)
  }
  // 选的 domain
  for (const dId of selectedDomainIds.value) {
    walkDomain(hierarchyMap.value[dId])
  }
  return [...result]

  function walkSubDomain(info) {
    if (!info) return
    for (const smId of (smChildCount.value.keys())) {
      const smInfo = hierarchyMap.value[smId]
      if (smInfo?.subDomainId === info.subDomainId) {
        const cnt = smChildCount.value.get(smId) || 0
        if (cnt > 0) {
          for (let i = 0; i < cnt; i++) result.add(`__sm_${smId}_${i}__`)
        }
      }
    }
  }
  function walkDomain(info) {
    if (!info) return
    for (const smId of (smChildCount.value.keys())) {
      const smInfo = hierarchyMap.value[smId]
      if (smInfo?.domainId === info.domainId) {
        const cnt = smChildCount.value.get(smId) || 0
        if (cnt > 0) {
          for (let i = 0; i < cnt; i++) result.add(`__sm_${smId}_${i}__`)
        }
      }
    }
  }
})

// 关键修复 v39: chip 数字从"4 源 id 总数"改为"扁平去重 BO 总数"
//   之前: domain(1)+sd(1)+sm(3)+bo(4) = 9 → chip 显示 "对象范围 9" (混杂 BO+层级 id)
//   之前问题: 跳到图表页, 图表页导航显示 "19对象" (真 BO 数) - 不一致
//   现在: domain 内所有 BO (N) + sd 内 (M) + sm 内 (K) + 已选 bo (J) - 去重 = 真 BO 数
//   跟图表页 businessObjects / objectRelations 口径完全一致
// 关键修复 v39.1: 始终使用扁平去重 BO 总数, 不再依赖 localSelectedBoCount
//   之前逻辑: localSelectedBoCount > 0 时直接返回, 导致显示 4 源 id 总数而非 BO 数
//   现在逻辑: 始终使用 flattenSelectedBoIds 计算扁平去重 BO 总数
const selectedBoCount = computed(() => {
  // 始终使用扁平去重 BO 总数
  const flatBoIds = flattenSelectedBoIds.value
  if (flatBoIds && flatBoIds.length > 0) {
    return new Set(flatBoIds).size
  }
  // 兜底: 4 源 id 总数 (旧行为, 兼容性)
  return (selectedBoIds.value?.length || 0) +
    (selectedDomainIds.value?.length || 0) +
    (selectedSubDomainIds.value?.length || 0) +
    (selectedServiceModuleIds.value?.length || 0)
})

// 关键修复 v40: 关系范围 chip 从 "selectedRelationCodes 数(节点数/关系类型编码数)" 改为
//   "selectedRelationIds 数(关系记录数)", 跟图表页 displayStats.total.objectRelations 口径完全一致
//   之前 (v39): selectedRelationCodes.length = 关系类型编码去重数 (e.g., 用户选 5 个不同 code → 显示 "5 关系")
//     → 跟"关系范围"树节点 count (= 实际关系数) 不一致; 跟图表页导航也不一致
//     → 用户视角: 选 5 个 code 后看到 chip 显示 "5 关系" 跟树节点 "(12)" 含义不同, 易混淆
//   现在 (v40): selectedRelationIds.length = 用户选择涉及的实际关系记录数
//     → 跟"关系范围"树节点 count 一致 (都是关系数)
//     → 跟图表页 filteredRelations.length 一致
//     → 跟管理页 "对象范围 chip" 用的 "BO 数" 口径一致
//   命名保持 relationCodesCount 不变, 因外部 (MultiObjectManagementPage.tabsExtraContext) 已
//     把它当 relationCount 用; 内部改用 selectedRelationIds 口径, 外部语义不变
const relationCodesCount = computed(() => {
  // 优先用 selectedRelationIds (精确关系记录数), 兜底用 selectedRelationCodes (类型编码数)
  const ids = selectedRelationIds.value
  if (ids && ids.length > 0) return ids.length
  return selectedRelationCodes.value?.length || 0
})

const filterCount = computed(() => {
  return filterSectionRef.value?.filterCount || 0
})

const annotationCount = computed(() => {
  return filterSectionRef.value?.annotationCount || 0
})

const relationCount = computed(() => {
  return filterSectionRef.value?.relationCount || 0
})

// [FIX 2026-09-04] 模板 #badge 用了 hasActiveFilter / filterBoCount / filterRelationCount
//   但 setup 段一直没声明, 触发 [Vue warn] Property "X" not accessed during render 但
//   实际渲染 "" → 显示空白. 之前逻辑: badge 永远不显示.
//   根因: 198-file merge (f8e78de) 引入模板, 漏 wired computeds.
//   修复: 用 filterSectionRef.filterCount (filterSection 暴露: 0/1/2, 0=无激活)
//   作为 hasActiveFilter 判定; filterBoCount 走 selectedBoCount (对象范围选中 BO 总数);
//   filterRelationCount 走 relationCount (filter 选中的关系编码数, filterSection 暴露).
const hasActiveFilter = computed(() => {
  return filterCount.value > 0
})
const filterBoCount = computed(() => {
  return selectedBoCount.value
})
const filterRelationCount = computed(() => {
  return relationCount.value
})

const scopeCategories = computed(() => {
  return metaObject.value?.hierarchy_scopes || []
})

const computedCategories = computed(() => {
  if (selectedBoIds.value.length === 0) return []

  return scopeCategories.value.map(cat => ({
    ...cat,
    count: 0
  }))
})

function handleObjectScopeChange({ boIds, domainIds, subDomainIds, serviceModuleIds }) {
  userToggledPanel = true  // [FIX 2026-08-16] 用户修改对象范围 → 停止自动展开关系面板
  selectedBoIds.value = boIds || []
  selectedDomainIds.value = domainIds || []
  selectedSubDomainIds.value = subDomainIds || []
  selectedServiceModuleIds.value = serviceModuleIds || []
  localSelectedBoCount.value = (boIds || []).length + (domainIds || []).length + (subDomainIds || []).length + (serviceModuleIds || []).length

  // OSS 变更时清空 relationCodes。
  // 关键：先同步 emitScopeChange 让 parent 更新 scopeIds.relationExtra = []，
  // 然后同步调用 loadRelationships 用空 codes 重建 RSS 树。
  // 不依赖 scheuleAutoLoad 的 300ms 延迟，避免时序窗口。
  // [v32-FIX] 用一次性标志位替代 restoredCodes 检查：
  //   首次 OSS change 时若 relationCodes 非空（从 chart 恢复），
  //   跳过清空保护 restore；之后再改 OSS 则正常清空 RSS。
  const restoredCodes = props.scopeIds?.relationExtra?.relationCodes
  const hasRestoredCodes = restoredCodes && restoredCodes.length > 0
  if (!_restoreProtectionConsumed.value && hasRestoredCodes) {
    // 首次：跳过清空，保护 restore 状态
    _restoreProtectionConsumed.value = true
  } else {
    // 后续：正常清空 RSS
    _restoreProtectionConsumed.value = true  // 标志已消费
    selectedRelationCodes.value = []
    // [FIX 2026-08-15] 同步清空 selectedRelationIds。
    //   之前只清 relationCodes 不清 relationIds，导致 emitScopeChange 发出
    //   { relationCodes: [], relationIds: [旧值] }，父级 relationExtra.relationIds 保留旧值，
    //   EmbeddedChartView 对象范围变更并行刷新时读到旧 relationIds → 旧关系连线残留。
    selectedRelationIds.value = []
    emitScopeChange()
  }
  // emitScopeChange 同步执行 parent 的 handleScopeChange，scopeIds.relationExtra 现在是 []

  // 切换到 RelationScopeSection 触发预设清空 + forceClear
  relationCodesClearTrigger.value++
  const exposed = relationScopeRef.value?.$
  if (exposed?.exposed?.forceClearChecked) {
    exposed.exposed.forceClearChecked()
  }
  // 同步加载 RSS 树：此时 scopeIds 已更新为空 codes，新树无选中节点
  // [性能优化] 不传 force (默认 false), OSS 变化时命中 version 级缓存只重建树
  relationScopeRef.value?.loadRelationships?.()
  trace.log('handleObjectScopeChange→clearRSS', { boCount: localSelectedBoCount.value })

  if ((boIds && boIds.length > 0) || (domainIds && domainIds.length > 0) ||
      (subDomainIds && subDomainIds.length > 0) || (serviceModuleIds && serviceModuleIds.length > 0)) {
    relationStale.value = true
  }
}

function handleRelationScopeChange({ relationCodes, relationIds }) {
  userToggledPanel = true  // [FIX 2026-08-16] 用户手动勾选关系 → 停止自动展开
  selectedRelationCodes.value = relationCodes || []
  // [FIX] 传递 relationIds 用于精确过滤
  selectedRelationIds.value = relationIds || []
  emitScopeChange()
}

function handleFilterChange({ annotationCategories, relationCodes }) {
  userToggledPanel = true  // [FIX 2026-08-16] 用户修改过滤条件 → 停止自动展开
  selectedAnnotationCategories.value = annotationCategories || []
  selectedFilterRelationCodes.value = relationCodes || []
  emitScopeChange()
}

function handleTreeLoad(data) {
  treeData.value = data
  emit('load', data)
}

function handleRelationLoad() {
  relationStale.value = false
}

function emitScopeChange() {
  emit('scope-change', {
    boIds: selectedBoIds.value,
    selectedBusinessObjectIds: selectedBoIds.value,
    relationCodes: selectedRelationCodes.value,
    relationIds: selectedRelationIds.value,
    categoryTypes: computedCategories.value.map(c => c.id),
    selectedDomainIds: selectedDomainIds.value,
    selectedSubDomainIds: selectedSubDomainIds.value,
    selectedServiceModuleIds: selectedServiceModuleIds.value,
    effectiveDomainIds: effectiveDomainIds.value,
    effectiveSubDomainIds: effectiveSubDomainIds.value,
    effectiveServiceModuleIds: effectiveServiceModuleIds.value,
    annotationCategories: selectedAnnotationCategories.value,
    filterRelationCodes: selectedFilterRelationCodes.value
  })
}

function getCheckedBoIds() {
  return selectedBoIds.value
}

function getSelectedRelationCodes() {
  return selectedRelationCodes.value
}

function clearObjectScope() {
  objectScopeRef.value?.clear()
  selectedBoIds.value = []
  selectedDomainIds.value = []
  selectedSubDomainIds.value = []
  selectedServiceModuleIds.value = []
  localSelectedBoCount.value = 0
  relationStale.value = false
  emitScopeChange()
}

function clearRelationScope() {
  relationScopeRef.value?.clear()
  selectedRelationCodes.value = []
  selectedRelationIds.value = []
  emitScopeChange()
}

function clearFilterCondition() {
  filterSectionRef.value?.clearAll()
  selectedAnnotationCategories.value = []
  selectedFilterRelationCodes.value = []
  emitScopeChange()
}

function clearAnnotationFilter() {
  const total = filterSectionRef.value?.selectedAnnotations?.length || 0
  if (total === 0) return
  filterSectionRef.value?.setFilters({
    annotationCategories: [],
    relationCodes: filterSectionRef.value?.selectedRelations || []
  })
  selectedAnnotationCategories.value = []
  emitScopeChange()
}

function clearRelationFilter() {
  const total = filterSectionRef.value?.selectedRelations?.length || 0
  if (total === 0) return
  filterSectionRef.value?.setFilters({
    annotationCategories: filterSectionRef.value?.selectedAnnotations || [],
    relationCodes: []
  })
  selectedFilterRelationCodes.value = []
  emitScopeChange()
}

function clear() {
  objectScopeRef.value?.clear()
  relationScopeRef.value?.clear()
  selectedBoIds.value = []
  selectedDomainIds.value = []
  selectedSubDomainIds.value = []
  selectedServiceModuleIds.value = []
  selectedRelationCodes.value = []
  selectedRelationIds.value = []
  localSelectedBoCount.value = 0
  relationStale.value = false
  emitScopeChange()
}

function loadTreeData() {
  objectScopeRef.value?.loadTreeData()
}

// [shortcut dev] 全选所有业务对象，用于 shortcut 模式自动全选
async function selectAll() {
  // [FIX 2026-08-07] 增加等待: objectScopeRef 可能还未挂载
  // [FIX 2026-08-07] 后端 API 响应慢 (16s+), 增加等待到 100 次 × 200ms = 20s
  for (let i = 0; i < 100; i++) {
    if (objectScopeRef.value?.handleSelectAll) break
    await new Promise(resolve => setTimeout(resolve, 200))
  }
  return objectScopeRef.value?.handleSelectAll()
}

// [shortcut dev] 按编码选择特定节点范围，用于 scopeCode 参数
//   例如 selectByCode('SCP') 选择"供应链计划"子领域及其所有子孙
async function selectByCode(code) {
  // [FIX 2026-08-07] 增加等待: objectScopeRef 可能还未挂载
  // [FIX 2026-08-07] 后端 API 响应慢 (16s+), 增加等待到 100 次 × 200ms = 20s
  for (let i = 0; i < 100; i++) {
    if (objectScopeRef.value?.selectByCode) break
    await new Promise(resolve => setTimeout(resolve, 200))
  }
  return objectScopeRef.value?.selectByCode(code)
}

// [shortcut dev] 按多个编码选择多个节点范围，用于 scopeCodes 参数
//   例如 selectByCodes(['SCP', 'SCM']) 选择多个子领域
async function selectByCodes(codes) {
  // [FIX 2026-08-07] 增加等待: objectScopeRef 可能还未挂载
  // [FIX 2026-08-07] 后端 API 响应慢 (16s+), 增加等待到 100 次 × 200ms = 20s
  for (let i = 0; i < 100; i++) {
    if (objectScopeRef.value?.selectByCodes) break
    await new Promise(resolve => setTimeout(resolve, 200))
  }
  return objectScopeRef.value?.selectByCodes(codes)
}

async function refresh() {
  objectScopeRef.value?.loadTreeData({ silent: true })
  // [性能优化] 编辑/新增/删除后触发, force=true 跳过缓存强制重拉
  await relationScopeRef.value?.loadRelationships({ force: true })
}

async function loadRelationTypes() {
  try {
    const result = await EnumService.loadOptions('relation_type')
    return result
  } catch (e) {
    console.error('[RelationScopeTree] Failed to load relation types:', e)
    return []
  }
}

let autoLoadTimer = null
let autoLoadInProgress = false
let pendingLoad = false
function scheduleAutoLoad() {
  clearTimeout(autoLoadTimer)
  if (autoLoadInProgress) {
    pendingLoad = true
    return
  }
  autoLoadTimer = setTimeout(async () => {
    autoLoadInProgress = true
    pendingLoad = false
    try {
      await relationScopeRef.value?.loadRelationships()
    } finally {
      autoLoadInProgress = false
      if (pendingLoad) {
        scheduleAutoLoad()
      }
    }
  }, 300)
}
watch(selectedBoIds, scheduleAutoLoad)
watch(selectedDomainIds, scheduleAutoLoad)
watch(selectedSubDomainIds, scheduleAutoLoad)
watch(selectedServiceModuleIds, scheduleAutoLoad)

// [FIX] 从图表展示返回时, 父级 restore 会更新 scopeIds; 新挂载的 tree 本地 state
// (selectedDomainIds / selectedSubDomainIds / selectedServiceModuleIds) 需要从 props 同步,
// 否则后续 filter / relation change 触发的 emitScopeChange 会用空值覆盖父级已 restore 的值
// immediate: true 是必要的: 新 child mount 时, props 已经携带了父级 restore 后的 [129],
// 但 watch 默认不立即触发,会导致 local state 一直是 [], 进而后续 emit 用空值覆盖父级
function syncFromProps(getter, target) {
  watch(getter, (newVal) => {
    if (!newVal) return
    if (JSON.stringify(newVal) === JSON.stringify(target.value)) return
    target.value = [...newVal]
  }, { deep: true, immediate: true })
}
syncFromProps(() => props.scopeIds?.domain?.selected, selectedDomainIds)
syncFromProps(() => props.scopeIds?.sub_domain?.selected, selectedSubDomainIds)
syncFromProps(() => props.scopeIds?.service_module?.selected, selectedServiceModuleIds)
// [FIX] restore 路径下也要同步 relationExtra 里的 codes/ids 到本地 scopeSource ref，
// 否则后续 RSS 的 preservedCheckedKeys → emit scope-change 链会用空值覆盖父级已 restore 的值
syncFromProps(() => props.scopeIds?.relationExtra?.relationCodes, selectedRelationCodes)
syncFromProps(() => props.scopeIds?.relationExtra?.relationIds, selectedRelationIds)

watch(() => props.versionId, () => {
  selectedBoIds.value = []
  selectedDomainIds.value = []
  selectedSubDomainIds.value = []
  selectedServiceModuleIds.value = []
  selectedRelationCodes.value = []
  localSelectedBoCount.value = 0
  relationStale.value = false
  treeData.value = []
})

onMounted(() => {
  if (coordinator) {
    coordinator.register('scopeTree', refresh)
  }
})

onUnmounted(() => {
  if (coordinator) {
    coordinator.unregister('scopeTree')
  }
})

defineExpose({
  source: scopeSource.source,
  getCheckedBoIds,
  getSelectedRelationCodes,
  clear,
  clearObjectScope,
  clearRelationScope,
  clearFilterCondition,
  clearAnnotationFilter,
  clearRelationFilter,
  loadTreeData,
  // [shortcut dev] 全选所有业务对象
  selectAll,
  // [shortcut dev] 按编码选择特定节点范围
  selectByCode,
  // [shortcut dev] 按多个编码选择多个节点范围
  selectByCodes,
  refresh,
  loadRelationTypes,
  selectedAnnotationCategories,
  selectedFilterRelationCodes,
  selectedBoCount,
  relationCodesCount,
  filterCount,
  annotationCount,
  relationCount,
  // [TEST-ONLY] 暴露内部状态供 debug 模式诊断
  _test: {
    get treeData() { return objectScopeRef.value?._test?.treeData || [] },
    get loading() { return objectScopeRef.value?._test?.loading ?? false },
    get checkedKeys() { return objectScopeRef.value?._test?.checkedKeys || [] }
  }
})
</script>

<style scoped>
.relation-scope-tree {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: var(--color-bg-container);
  overflow: hidden;
}

:deep(.collapsible-panel) {
  border-bottom: var(--border-width-thin) solid var(--color-border);
  flex-shrink: 0;
}

:deep(.collapsible-panel:last-child) {
  border-bottom: none;
}

:deep(.collapsible-panel .collapsible-panel__container) {
  border-right: none;
}

:deep(.collapsible-panel .collapsible-panel__resizer) {
  display: none;
}

:deep(.collapsible-panel.is-collapsed) {
  width: 100% !important;
  min-width: 100% !important;
  flex: 0 0 auto !important;
}

:deep(.collapsible-panel.is-collapsed .collapsible-panel__header) {
  border-bottom: none;
}

:deep(.collapsible-panel.is-collapsed ~ .collapsible-panel .collapsible-panel__header) {
  border-bottom: none;
}

.rst-panel-object {
  flex: 0 1 auto;
  min-height: 48px;
}

.rst-panel-relation {
  flex: 0 1 auto;
  min-height: 48px;
}

.rst-panel-filter {
  flex: 0 1 auto;
  min-height: 48px;
}

/* [布局设置 sidebar 整合] 第 4 panel: 布局设置 — 展开时占满剩余空间 */
.rst-panel-layout:not(.is-collapsed) {
  flex: 1 1 0;
  min-height: 200px;
}

/* v39: 过滤条件 badge 样式 */
.filter-badge-text {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  background: var(--color-primary-bg, #fff7ed);
  color: var(--color-primary, #ea580c);
  border-radius: 10px;
  font-size: var(--font-size-xs, 11px);
  font-weight: 500;
  flex-shrink: 0;
  max-width: 200px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* [FIX 2026-08-15] 面板互斥布局: 展开的面板占满剩余空间, 折叠面板始终压成标题条.
   替代原 :has() 方案 — 旧实现 `.relation-scope-tree:has(.rst-panel-relation.is-collapsed)
   .rst-panel-object { flex: 1 }` 依赖 :has() 支持 + 只处理关系折叠一种情况,
   浏览器不支持或对象树较短时折叠面板可能悬浮出现"半展开"空隙.
   现按根容器上的 rst-active-* 类显式选择"当前展开面板", 折叠面板一律 flex: 0 0 auto
   (48px 标题条), 保证任何情况下都无半折叠空隙. */
.rst-panel-object:not(.is-collapsed) {
  flex: 1 1 0;
  min-height: 200px;
}

.rst-panel-filter:not(.is-collapsed) {
  flex: 1 1 0;
  min-height: 200px;
}

.relation-scope-tree.rst-active-object .rst-panel-object,
.relation-scope-tree.rst-active-relation .rst-panel-relation,
.relation-scope-tree.rst-active-filter .rst-panel-filter,
.relation-scope-tree.rst-active-layout .rst-panel-layout {
  flex: 1 1 0;
  min-height: 200px;
}

/* [FIX] 关系范围面板展开时, 给 .collapsible-panel 一个明确的高度
   原因: CollapsiblePanel 内部是 flex 嵌套 (panel → container → header + content),
   当外层 .rst-panel-relation 用 flex: 0 1 auto 时, 其尺寸由内容决定, 而
   .collapsible-panel__content 因循环依赖坍缩为 0, 导致 RSS 树被裁掉。
   用 :not(.is-collapsed) 在面板展开时切换为 flex: 1 1 0, 让面板占满可用空间,
   这样 content 才有高度。
*/
.rst-panel-relation:not(.is-collapsed) {
  flex: 1 1 0;
  min-height: 200px;
}

/* [FIX] CollapsiblePanel 内部 container 高度撑满, 让 content 区域有空间 */
.rst-panel-relation:not(.is-collapsed) :deep(.collapsible-panel) {
  height: 100%;
}
.rst-panel-relation:not(.is-collapsed) :deep(.collapsible-panel__container) {
  height: 100%;
}

/* ============================================================
   [窄屏分组切换 · P0/P1 · 2026-10-18]
   桌面端默认隐藏。与 MasterDetailLayout 的 __scrim 同一手法:
   节点常驻 DOM、显隐完全交给 CSS —— 不引入第二套 JS 断点状态, 否则会出现
   「JS 判定窄屏 / CSS 媒体查询宽屏」不同步, 导致 tab 行与 panel header 同时
   消失或同时出现。桌面端 display:none, 不占位、不拦截点击, DOM 差异仅一个空 div。
   ============================================================ */
.rst-narrow-tabs {
  display: none;
}

@media (max-width: 768px) {
  /* tab 行: 一行放不下时横向滚动(3~4 个 tab 在 320px 极窄屏会挤), 隐藏滚动条 */
  .rst-narrow-tabs {
    display: flex;
    flex: 0 0 auto;
    align-items: stretch;
    gap: 4px;
    padding: 0 12px;
    background: var(--color-bg-container);
    border-bottom: 1px solid var(--color-border);
    overflow-x: auto;
    scrollbar-width: none;
    -webkit-overflow-scrolling: touch;
  }

  .rst-narrow-tabs::-webkit-scrollbar {
    display: none;
  }

  .rst-narrow-tab {
    display: flex;
    align-items: center;
    gap: 4px;
    flex: 0 0 auto;
    padding: 0 12px;
    border: none;
    border-bottom: 2px solid transparent;
    background: transparent;
    color: var(--color-text-secondary);
    font-size: var(--font-size-sm);
    font-family: inherit;
    white-space: nowrap;
    cursor: pointer;
    /* 44px 命中区(Material 最小触控目标 48px, 这里受 tab 行总高限制取 44) */
    min-height: 44px;
  }

  .rst-narrow-tab.is-active {
    color: var(--color-primary);
    border-bottom-color: var(--color-primary);
    font-weight: var(--font-weight-medium, 500);
  }

  .rst-narrow-tab-badge {
    padding: 1px 6px;
    border-radius: 8px;
    background: var(--color-bg-secondary);
    color: var(--color-text-tertiary);
    font-size: var(--font-size-xs, 11px);
    line-height: 1.4;
  }

  .rst-narrow-tab.is-active .rst-narrow-tab-badge {
    background: var(--color-primary-bg, #fff7ed);
    color: var(--color-primary);
  }

  /* 过滤条件的激活态用小圆点, 不塞数字 —— 它的 badge 是「N 对象 · M 关系」双计数,
     数字放进单行 tab 会撑破布局(这正是原来 header 里用 filter-badge-text 的原因)。 */
  .rst-narrow-tab-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--color-primary);
  }

  /* 隐藏 4 个 panel 的 header —— 标题语义已由上面的 tab 行承载。
     折叠态 panel 本就只剩 header(content 被 v-show 置 false), header 一隐藏
     即彻底归零高度; 展开态保留 content。这是 chrome 从 244px 降到 140px 的全部来源。
     :deep() 必须 —— header 在 CollapsiblePanel 子组件内, scoped 选择器打不穿。 */
  .relation-scope-tree :deep(.collapsible-panel__header) {
    display: none;
  }

  /* [P1] 关键: 上面 .rst-panel-* 的 min-height: 48px 挂在 panel 自身而非 header,
     header 隐藏后它仍在撑高 —— 3 个折叠 panel 照样各占 48px, tab 行就白做了。
     collapsed 态必须显式清零(min-height 优先级高于纯 height:0 的自然收缩)。 */
  .relation-scope-tree :deep(.collapsible-panel.is-collapsed) {
    min-height: 0;
    flex: 0 0 auto;
    border-bottom: none;
  }

  /* header 没了以后 panel 之间残留的 border-bottom 会在 tab 行下方多画一条线,
     收起该分隔, 改由 tab 行的 border-bottom 统一承担。 */
  .relation-scope-tree :deep(.collapsible-panel) {
    border-bottom: none;
  }

  /* [P0 补正 · 2026-10-18] 让展开的 panel 吃掉可用高度, 树区才能变高。
     实测(390x844, YonBIP/V50): header 隐藏后 chrome 从 244px 降到 ~144px,
     但 .oss-tree-container 的 min-height:150px 是给桌面端左树写的下限(避免树太矮),
     在窄屏成了硬地板 —— 树区锁死 150px = 3.8 行, 最后一行仍被切一半(用户截图原问题)。

     为什么不用 flex:1 1 0: 窄屏下面板是 position:absolute、高度自适应, 父级没有确定
     高度, flex-basis:0 会把整条链路算成 0。实测踩过: 面板塌到 74px、三个 panel 全 h=0。
     正确做法是解除树的硬地板、改由面板的 min-height 提供可用高度, 树再 flex:1 吃掉余量。 */
  /* 窄屏给展开态一个可用高度: 桌面端 .rst-panel-*:not(.is-collapsed) 的
     min-height:200px 在窄屏下太矮(树区只剩 3.8 行)。取 300px, 在 844px 机型上
     减去 tab 行 45px 后树区约 255px ≈ 6.4 行, 且仍在面板 70vh 天花板之下。 */
  .relation-scope-tree .rst-panel-object:not(.is-collapsed),
  .relation-scope-tree .rst-panel-relation:not(.is-collapsed),
  .relation-scope-tree .rst-panel-filter:not(.is-collapsed),
  .relation-scope-tree .rst-panel-layout:not(.is-collapsed) {
    min-height: 300px;
  }

  /* ObjectScopeSection / RelationScopeSection 的树容器解除下限, 让它 flex:1 吃满 panel。
     :deep() 必须 —— 这两个是子组件。 */
  .relation-scope-tree :deep(.oss-tree-container),
  .relation-scope-tree :deep(.rss-tree-container),
  .relation-scope-tree :deep(.rst-tree-container) {
    min-height: 0;
  }
}
</style>
