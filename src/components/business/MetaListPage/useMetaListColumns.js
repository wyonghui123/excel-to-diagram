import { computed, ref, unref } from 'vue'
import { useBreakpoints } from '@/composables/useBreakpoints'
import EnumService from '@/services/meta/enumService'
import { resolveEnumTagType } from '@/utils/enumColor'
import { evalCondition } from '@/utils/conditionDict'

/**
 * [13.10 B2 2026-12-13] 纯函数（导出仅为可单测）：从列声明构建
 * prop → criticality 映射；无声明时返回空 Map（调用方据此走零开销路径）。
 */
export function buildCriticalityMap (columns) {
  const map = new Map()
  for (const col of columns || []) {
    const crit = col && col.criticality
    if (crit && crit.when && crit.style) map.set(col.prop, crit)
  }
  return map
}

/**
 * [13.10 B2 2026-12-13] 纯函数：el-table 的 cell-class-name 求值；
 * 未声明该列或条件未命中返回 ''（等价于不加类名）。
 */
export function resolveCellClassName (criticalityMap, row, column) {
  const crit = criticalityMap.get(column && column.property)
  if (!crit) return ''
  return evalCondition(crit.when, row) ? `cell-criticality-${crit.style}` : ''
}

/**
 * [T14 拆分] MetaListPage 列 / 卡片 / FK / 枚举徽标等展示派生逻辑。
 * 纯搬移自 MetaListPage.vue 的 <script setup>，不改变行为。
 */
export function useMetaListColumns (props, ctx) {
  const {
    emit,
    preferredColumns,
    extraColumns,
    searchFields,
    paginationConfig,
    pagination,
    selectedIds,
    data,
    handleSelectionChange,
    getCellValue,
    columns,
    metaConfig,
    metaService,
    hasDetailPageRoute
  } = ctx

  const { isMobile } = useBreakpoints()

  /* [13.10 B2 2026-12-13] 列级条件告警样式（Fiori criticality 窄口径）。
     - 只在「列上有声明」时建一次 Map（prop → {when, style}）；
     - 生产 YAML 零声明 ⇒ Map 恒空，hasCriticality=false，父组件把
       cell-class-name 绑成 undefined，el-table 完全走原路径（零额外开销）；
     - 命中条件才加 `cell-criticality-<style>`，不改取值/可编辑性/排序。 */
  const criticalityMap = computed(() => buildCriticalityMap(columns.value))

  const hasCriticality = computed(() => criticalityMap.value.size > 0)

  function cellClassName (scope) {
    return resolveCellClassName(criticalityMap.value, scope && scope.row, scope && scope.column)
  }

// [DECORATIVE] [NEW] v1.3 / FR-6.4: 读取 display_value（优先后端注入）
// getCellValue 已处理 display_values，此处薄封装供模板用
function getCellDisplayValue(row, column) {
  return getCellValue(row, column.prop)
}

/* ==========================================================================
   [2026-10-12 移动端] 表格列降级
   窄屏下宽表格必须横向滚动才能读，390px 屏幕一次只能看到 1-2 列。
   后端 view-config 的 columns 带importance 字段，实测取值 high/medium/low
   (如 name=high、code=medium、created_at=low)，据此分级:
     - high→ 始终保留
     - medium / low → 窄屏隐藏
   无importance 的列按 low 处理(保守隐藏)，若隐藏后一列不剩则放弃降级。
   不改动 PC 端行为：isMobile 为 false 时原样返回。
   ========================================================================== */

/* ==========================================================================
   [窄屏搜索框 placeholder 截断 2026-10-18]
   根因：placeholder 直接把全部可搜索字段名拼进来
        （`搜索 ${labels.join('/')}...`），字段数一多就顶破 280px 输入框 ——
        实测 390x844 备注区为「搜索 分类/内容/关联对象类型/创建人...」，
        文字尾部被裁掉，同时把 .toolbar 撑出多余横向滚动条、压住按钮。
   为什么不用 CSS 截断：placeholder 渲染在原生 input::placeholder 上，
        CSS 截断会连带裁掉用户已输入的文字，属功能受损。
   改为按屏宽改文案：窄屏只留首个字段名 + 数量概括，PC 端原样不变。
   ========================================================================== */
const searchPlaceholder = computed(() => {
  const labels = (searchFields.value || []).map(f => f.label)
  if (!labels.length) return ''
  if (!isMobile.value || labels.length <= 1) return `搜索 ${labels.join('/')}...`
  return `搜索 ${labels[0]} 等 ${labels.length} 项...`
})

/* [2026-12-13] 纯 UI 追加列（如「行内操作」列）。
   与元数据列分开处理，保证不影响存量页面：
     - 不参与 useListPreferences 的列序/隐藏；
     - 不参与窄屏 importance 降级（否则会被当成高优列或直接丢失）；
     - 强制关闭排序/筛选/拖拽，避免表头出现无效交互；
     - 单元格由复用方 `#cell-<prop>` 插槽接管渲染。
   未传 extraColumns 时（存量页面）行为完全不变。 */
const uiExtraColumns = computed(() =>
  (unref(extraColumns) || []).map(col => ({
    sortable: false,
    filterable: false,
    showOverflowTooltip: false,
    resizable: false,
    align: 'left',
    ...col
  }))
)

const tableColumns = computed(() => {
  // [M3] 整页列表使用个性化列序/隐藏；embedded/dialog 的 prefs 为空，等价 visibleColumns
  const columns = preferredColumns.value
  const extra = uiExtraColumns.value
  // 追加列始终排在数据列之后（含 fixed: right 的操作列）
  const withExtra = (cols) => (extra.length ? [...cols, ...extra] : cols)
  if (!isMobile.value) return withExtra(columns)
  const keep = columns.filter(c => c.importance === 'high')
  // 无high 列时不降级，否则表格会被清空
  return keep.length > 0 && keep.length < columns.length
    ? withExtra(keep)
    : withExtra(columns)
})

/* ==========================================================================
   [2026-10-13 移动端] 卡片列表
   为什么不用横向滚动：实测 el-table 在 390px 下 body-wrapper 的
   scrollWidth 等于 clientWidth(可滑距离 0)，而内层<table>实际宽 1865px，
   Element Plus 用 overflow:hidden 一刀切掉 → 11 列只能看到 2 列，且真机
   拖拽 scrollLeft 恒为 0。给 .el-table 加 min-width 只能让表头可滚、
   表体仍锁死(两者是独立 wrapper)，会出现表头与表体错位。故窄屏改渲染
   卡片，彻底绕开列宽问题。
   卡片结构: importance=high 的列作主标题，其余列作键值行。列集合仍取
   visibleColumns 全量（不是 tableColumns），否则卡片只剩一个标题、
   丢掉所有细节字段。

   [FIX 2026-10-13 复用方回归] 只在 displayMode==='page' 时卡片化。
   MetaListPage 有 3 类复用方，窄屏下只有整页列表该换成卡片:
     - page     独立页面(GenericObjectList / TaskCenter 等)→ 卡片
     - embedded 详情页内的关联区(ObjectPage/AssociationSection)→ 保持表格，
                它是宽内容区里的一块纵向切片，卡片会把每行撑得很高，
                且详情页本身在窄屏已是单列堆叠，再套卡片是双重放大
     - dialog   SearchHelpDialog 内嵌选择列表 → 保持表格，
                该弹窗自身已限宽到 92vw，且强依赖 el-table 的
                row-click/row-dblclick 与多选交互
   ========================================================================== */
const useCardView = computed(() => isMobile.value && props.displayMode === 'page')

/* ==========================================================================
   [2026-10-13 移动端] 分页器布局
   之前用 CSS 隐藏 .el-pagination__total/__sizes/__jump 来解决窄屏溢出，
   代价是把「共 N 条」「每页条数」全藏了——用户只剩一个孤零零的页码，
   既不知道总量也不知道自己在第几页(截图实测: 只剩 < 1 >)。
   Element Plus 的 layout 是声明式的，窄屏直接换一份更短的布局即可，
   不需要 display:none 副作用。
   保留 total(唯一的信息来源) + prev/pager/next，
   去掉 sizes(128px) 与 jumper(114px) —— 这两个是可选项，缺失不影响功能。
   ========================================================================== */
const effectivePaginationLayout = computed(() =>
  useCardView.value ? 'total, prev, pager, next' : paginationConfig.value.layout
)

// 页码按钮个数: Element Plus 默认 7，窄屏放不下，收到 5
const effectivePagerCount = computed(() => (useCardView.value ? 5 : 7))

/* [FIX 2026-10-13] 内容不足一页时不显示分页器。
   Ant Design 数据展示规范：「when the content of the page is less than one
   page, the pager will not be displayed」。窄屏一屏仅能放 3 张卡片，分页条
   白占约 64px 高度。只在卡片视图生效，PC 端分页器是重要的规模信息
   （用户据此判断数据量），不应隐藏。
   注意：useMetaList 返回的 pagination 是 reactive 对象（模板里直接用
   pagination.current），不是 ref，写 pagination.value.total 会取到
   undefined 并让整个列表区渲染中断。 */
const showPagination = computed(() =>
  useCardView.value ? pagination.total > pagination.pageSize : true
)

const cardPrimaryColumn = computed(() => {
  // 主标题优先取 businessKey(语义最准)，退化到 importance=high，再退化到第一列
  const columns = preferredColumns.value
  const highs = columns.filter(c => c.importance === 'high')
  return columns.find(c => isBusinessKeyColumn(c)) ||
    highs[0] ||
    columns[0] || null
})

const cardColumns = computed(() => {
  const primary = cardPrimaryColumn.value
  if (!useCardView.value || !primary) return []
  return preferredColumns.value.filter(c => c.prop !== primary.prop)
})

function cardPrimary(row) {
  const primary = cardPrimaryColumn.value
  return primary ? getCellDisplayValue(row, primary) : null
}

/* 卡片上的行选择：el-table 的 selection 列在卡片模式下不存在，
   需手动维护并回写给 useMetaList 的 handleSelectionChange，
   否则批量操作拿不到选中行。 */
function isCardSelected(row) {
  const key = props.rowKey || 'id'
  return selectedIds.value.has(row[key])
}

function toggleCardSelection(row, checked) {
  const key = props.rowKey || 'id'
  const next = data.value.filter(r => {
    if (r[key] === row[key]) return checked
    return selectedIds.value.has(r[key])
  })
  handleSelectionChange(next)
  emit('selection-change', next)
}


function isFkColumn(column) {
  if (!column?.valueHelpConfig?.source) return false
  return column.valueHelpConfig.source.type === 'bo'
}

function getFkTargetObjectType(column) {
  if (!isFkColumn(column)) return null
  return column.valueHelpConfig.source.target_bo || null
}

// [FK 2026-10-22 跳转落点口径] 优先 detail_target_bo（配置了才落到基表），
//   缺省回退 target_bo —— 与旧行为一致。
function getFkLinkObjectType(column) {
  if (!isFkColumn(column)) return ''
  return column.valueHelpConfig.source.detail_target_bo || ''
}

// [FK 2026-10-22] 落点 id 由后端 enrichment 下发（{列名}_link_id）；
//   未下发时传 undefined，让 FkLinkField 回退用 FK 原值。
function getFkLinkId(row, column) {
  const prop = column.prop
  if (!prop) return undefined
  return row[`${prop}_link_id`]
}

/**
 * 获取 FK 列对应的 ID 值（而非显示文本）
 *
 * FK 显示列（如 service_module_name）的 column.prop 是显示列名，
 * row[column.prop] 拿到的是显示文本（如"采购管理"），不能作为导航 ID。
 * 需要通过 api_param_key 或 value_help.source.value_field 推导出 FK ID 字段名，
 * 再从 row 中取实际 ID 值（如 row.service_module_id = 42）。
 */
function getFkIdValue(row, column) {
  // 1. 优先用 api_param_key（YAML 显式声明的 FK 字段映射）
  const apiParamKey = column.apiParamKey || column.api_param_key
  if (apiParamKey && row[apiParamKey] != null) {
    return row[apiParamKey]
  }

  // 2. 从 value_help.source 推导：target_bo + '_id'
  const targetBo = column.valueHelpConfig?.source?.target_bo
  if (targetBo) {
    const fkIdKey = `${targetBo}_id`
    if (row[fkIdKey] != null) {
      return row[fkIdKey]
    }
  }

  // 3. 兜底：如果 column.prop 本身就是 _id 结尾，直接用
  if (column.prop?.endsWith('_id')) {
    return row[column.prop]
  }

  // 4. 最后兜底：返回原始值（可能不正确，但保持向后兼容）
  return row[column.prop]
}

/**
 * 确定 FK 链接的详情页打开模式
 *
 * 规则：
 * 1. 目标对象类型在 YAML 中配置了 detail_mode: page → 'page'
 * 2. 当前列表自身是 drawer 模式（非 page），且目标对象类型也在
 *    MultiObjectManagementPage 的 tabs 中 → 'drawer'（在侧边打开）
 * 3. 其他情况 → 'page'（默认跳转独立页面）
 */
function getFkDetailMode(column) {
  const targetBo = column.valueHelpConfig?.source?.target_bo
  if (!targetBo) return 'page'

  // 检查目标对象类型的 view config 中是否配置了 detail_mode: page
  const targetViewConfig = metaService.getViewConfigSync(targetBo)
  if (targetViewConfig?.data?.list?.detail_mode === 'page') {
    return 'page'
  }

  // 当前列表是 drawer 模式（非 page），且目标对象类型也在同页面 tabs 中
  // → 使用 drawer 模式，在侧边打开目标对象详情
  if (!hasDetailPageRoute() && isTargetInSamePage(targetBo)) {
    return 'drawer'
  }

  // 默认：跳转独立页面
  return 'page'
}

/**
 * 判断目标对象类型是否在当前页面的 tabs 中
 * （用于 MultiObjectManagementPage 上下文中的 FK 链接）
 */
function isTargetInSamePage(targetBo) {
  // 检查 visibleColumns 中是否有该对象类型的列
  // 或通过 props.objectTypes 检查（如果父组件传入了）
  if (props.options?.objectTypes?.includes(targetBo)) {
    return true
  }
  // 检查当前 metaConfig 中是否有相关 tab 信息
  if (metaConfig.value?.tabs?.some(t => t.name === targetBo)) {
    return true
  }
  return false
}

function getFkDisplayValue(row, column) {
  const value = row[column.prop]
  if (value == null) return ''
  const displayKey = `${column.prop}_display`
  const nameKey = `${column.prop.replace(/_id$/, '')}_name`
  return row[displayKey] || row[nameKey] || value
}

function isBusinessKeyColumn(column) {
  return column?.businessKey === true
}

// [FR-008] 枚举统一接入：单元格展示与筛选共用 enumService 缓存（TTL 5 分钟 / LRU 100）
const columnEnumOptions = ref({})

function getColumnEnumValues(column) {
  const key = column?.prop
  const loaded = key ? columnEnumOptions.value[key] : null
  return loaded?.length ? loaded : (column?.enum_values || [])
}

async function loadColumnEnums() {
  const pending = columns.value.filter(
    col => col?.enum_type && col?.prop && !columnEnumOptions.value[col.prop]
  )
  if (pending.length === 0) return
  const loaded = {}
  await Promise.all(pending.map(async (col) => {
    const values = await EnumService.loadOptions(col.enum_type, { cache: true, throwError: false })
    if (values?.length) loaded[col.prop] = values
  }))
  if (Object.keys(loaded).length > 0) {
    columnEnumOptions.value = { ...columnEnumOptions.value, ...loaded }
  }
}

function isBadgeColumn(column) {
  return column?.widget === 'badge' ||
    getColumnEnumValues(column).length > 0 ||
    (column?.options && column.options.length > 0 && column.widget === 'tag')
}

function getBadgeTagType(row, column) {
  const rawValue = row[column.prop]
  
  if (column.badgeColors) {
    const mappedColor = column.badgeColors[rawValue]
    if (mappedColor) return resolveEnumTagType(mappedColor)
    if (column.type === 'boolean') {
      const altColor = column.badgeColors[rawValue ? true : false] || column.badgeColors[rawValue ? 'true' : 'false']
      if (altColor) return resolveEnumTagType(altColor)
    }
  }
  
  const enumValues = getColumnEnumValues(column)
  if (enumValues.length > 0) {
    let matched = enumValues.find(e => e.value === rawValue)
    if (!matched && column.type === 'boolean') {
      matched = enumValues.find(e =>
        e.value === rawValue ||
        e.value === Boolean(rawValue) ||
        (typeof e.value === 'boolean' && Number(e.value) === rawValue)
      )
    }
    if (matched?.color) return resolveEnumTagType(matched.color)
  }
  
  return ''
}

function getBadgeDisplayValue(row, column) {
  const rawValue = row[column.prop]
  const enumValues = getColumnEnumValues(column)
  if (rawValue === '') return '-'

  if (rawValue == null) {
    if (enumValues.length > 0) {
      const fallback = enumValues.find(e =>
        e.value === 0 || e.value === false || String(e.value) === '0'
      )
      if (fallback) return fallback.label
    }
    return '-'
  }

  // [FIX V015e 2026-07-10] 兜底清洗历史脏 enum code (legacy_null / null 字符串 / 'undefined')
  //   原 BUG: 数据库早期导入数据时, 后端对空 relation_type 写了字符串 'legacy_null' 占位.
  //     UI 走 getBadgeDisplayValue 后, rawValue='legacy_null' 不在 enum_values 里也不在 options 里,
  //     最终落到 `return rawValue` → 用户在关系类型列看到 'legacy_null'.
  //     期望: 显示 '-' (与空值一致).
  //   修复: 在最开头 (string 路径) 把这种 sentinel 值映射为 '-'.
  //   注意: 正则不能含 'a'/'g' 等字符, 否则会被 babel 误判为 regex flag (如 /...n/a/i → 'a' 无效 flag)
  //   所以 'n/a' 单独 check, 不放在字符集里.
  if (typeof rawValue === 'string') {
    const cleaned = rawValue.trim().toLowerCase()
    if (
      cleaned === 'null' ||
      cleaned === 'undefined' ||
      cleaned === 'none' ||
      cleaned === 'n/a' ||
      cleaned === 'na' ||
      /^legacy[_\s-]*null$/.test(cleaned)
    ) {
      return '-'
    }
  }
  
  if (typeof rawValue === 'boolean') {
    const matched = enumValues.find(e => e.value === rawValue || e.value === Number(rawValue))
    if (matched) return matched.label
    return rawValue ? '是' : '否'
  }

  if ((rawValue === 1 || rawValue === 0 || rawValue === '1' || rawValue === '0') && column.type === 'boolean') {
    const matched = enumValues.find(e => {
      const ev = e.value
      return String(ev) === String(rawValue) || ev === rawValue || ev === Boolean(rawValue)
    })
    if (matched) return matched.label
    return rawValue === 1 || rawValue === '1' ? '是' : '否'
  }

  if (enumValues.length > 0) {
    let matched = enumValues.find(e => e.value === rawValue)
    if (!matched) {
      matched = enumValues.find(e =>
        e.value === rawValue ||
        String(e.value) === String(rawValue) ||
        (column.type === 'boolean' && (e.value === Boolean(rawValue) || Number(e.value) === Number(rawValue)))
      )
    }
    if (matched) return matched.label
  }
  
  if (column.options) {
    const matched = column.options.find(o => o.value === rawValue || String(o.value) === String(rawValue))
    if (matched) return matched.label
  }
  
  return rawValue
}

function isDateRangeType(type) {
  return type === 'date-range' || type === 'daterange' || type === 'datetime-range' || type === 'datetimerange' || type === 'date_range'
}

function isNumberRangeType(type) {
  return type === 'number-range' || type === 'numberrange' || type === 'number_range'
}


function getFilterWidth(column) {
  const filterType = column.filter_type || 'search'
  if (filterType === 'date-range') return 320
  if (filterType === 'number-range') return 320
  if (filterType === 'select') return 200
  return 200
}


  return {
    isMobile,
    searchPlaceholder,
    tableColumns,
    hasCriticality,
    cellClassName,
    useCardView,
    effectivePaginationLayout,
    effectivePagerCount,
    showPagination,
    cardPrimaryColumn,
    cardColumns,
    cardPrimary,
    isCardSelected,
    toggleCardSelection,
    getCellDisplayValue,
    isFkColumn,
    getFkTargetObjectType,
    getFkLinkObjectType,
    getFkLinkId,
    getFkIdValue,
    getFkDetailMode,
    isTargetInSamePage,
    getFkDisplayValue,
    isBusinessKeyColumn,
    columnEnumOptions,
    getColumnEnumValues,
    loadColumnEnums,
    isBadgeColumn,
    getBadgeTagType,
    getBadgeDisplayValue,
    isDateRangeType,
    isNumberRangeType,
    getFilterWidth
  }
}
