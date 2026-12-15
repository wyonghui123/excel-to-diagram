/**
 * listViewService - 列表呈现层（table / board / calendar）纯函数
 *
 * [B2 §5.3 ②③ 2026-12-14] 见 docs/specs/spec-list-views-board-calendar-2026-12-14.md：
 * 视图只是呈现层 —— 取数 / 筛选 / 权限 / 动作 / 掩码只有一份。本模块只做
 * 「元数据 → 渲染参数」的派生，不请求、不脱敏、不判业务状态。
 */

/** 允许的呈现模式（与后端 lint V1 同源） */
export const LIST_VIEW_MODES = ['table', 'board', 'calendar']

export const LIST_VIEW_LABELS = {
  table: '表格',
  board: '看板',
  calendar: '日历'
}

const EMPTY_VIEWS = {
  default: 'table',
  enabled: ['table'],
  board: null,
  calendar: null,
  hasViews: false
}

/**
 * 从 ui-meta 载荷解析视图声明。
 * 未声明 views ⇒ 恒 table（hasViews=false），调用方走原分支。
 */
export function resolveListViews(metaConfig) {
  const raw = metaConfig?.list?.views
  if (!raw || typeof raw !== 'object') return { ...EMPTY_VIEWS }

  const enabled = Array.isArray(raw.enabled)
    ? raw.enabled.filter((mode) => LIST_VIEW_MODES.includes(mode))
    : ['table']
  const effective = enabled.length ? enabled : ['table']
  const fallback = effective.includes('table') ? 'table' : effective[0]
  const defaultView = effective.includes(raw.default) ? raw.default : fallback

  return {
    default: defaultView,
    enabled: effective,
    board: effective.includes('board') && raw.board && typeof raw.board === 'object'
      ? raw.board
      : null,
    calendar: effective.includes('calendar') && raw.calendar && typeof raw.calendar === 'object'
      ? raw.calendar
      : null,
    hasViews: effective.length > 1
  }
}

function _columnKey(column) {
  return column?.prop || column?.key || ''
}

function _columnOptions(column) {
  if (!column) return []
  if (Array.isArray(column.enum_values) && column.enum_values.length) return column.enum_values
  if (Array.isArray(column.options) && column.options.length) return column.options
  return []
}

/**
 * 看板列 = 分组字段的枚举值。
 * 顺序 SSOT 是枚举声明顺序（后端 enum_value.sort_order）；column_order 仅覆盖，
 * 不会成为第二份「列集合」定义。
 */
export function resolveBoardColumns(columns, groupField, columnOrder = []) {
  if (!groupField) return []
  const column = (columns || []).find((item) => _columnKey(item) === groupField)
  const options = _columnOptions(column)
  const resolved = options
    .filter((option) => option && option.value !== undefined && option.value !== null)
    .map((option, index) => ({
      value: option.value,
      label: option.label ?? String(option.value),
      color: option.color || '',
      order: index
    }))
  if (!Array.isArray(columnOrder) || !columnOrder.length) return resolved

  const rank = new Map()
  columnOrder.forEach((value, index) => rank.set(value, index))
  return resolved.slice().sort((a, b) => {
    const ra = rank.has(a.value) ? rank.get(a.value) : Number.MAX_SAFE_INTEGER
    const rb = rank.has(b.value) ? rank.get(b.value) : Number.MAX_SAFE_INTEGER
    if (ra !== rb) return ra - rb
    return a.order - b.order
  })
}

/**
 * 卡片字段：只引用 list.columns 的既有 key（复用列标题/渲染器/格式化）。
 */
export function resolveCardFields(columns, cardFieldKeys = []) {
  const byKey = new Map((columns || []).map((column) => [_columnKey(column), column]))
  return (cardFieldKeys || [])
    .map((key) => byKey.get(key))
    .filter(Boolean)
    .map((column) => ({
      prop: _columnKey(column),
      label: column.label || column.title || _columnKey(column),
      type: column.type || 'text',
      format: column.format || '',
      display_field: column.display_field || '',
      renderer: column.renderer || null,
      renderer_options: column.renderer_options || null,
      enum_values: _columnOptions(column)
    }))
}

/**
 * 卡片取值：直接使用后端下发的值（PII 已掩码），仅做枚举 label 映射与空值兜底。
 * 外键列（*_id）优先取后端下发的 `{prop}_display` / `{prop去id}_name` 展示值，
 * 与表格单元格同口径；前端不得二次脱敏、不得拼接未下发字段。
 */
export function formatCardValue(row, field) {
  if (!row || !field) return '-'
  let raw = row[field.prop]
  if (field.prop.endsWith('_id')) {
    const displayKey = `${field.prop}_display`
    const nameKey = `${field.prop.replace(/_id$/, '')}_name`
    raw = row[displayKey] ?? row[nameKey] ?? raw
  }
  if (raw === undefined || raw === null || raw === '') return '-'
  const options = field.enum_values || []
  const hit = options.find((option) => String(option.value) === String(raw))
  return hit ? (hit.label ?? String(raw)) : String(raw)
}

/** 卡片标题：优先 display 值，其次业务键/名称，最后行 id（不再拼装未下发字段）。 */
export function resolveCardTitle(row, cardFields = [], titleField = '') {
  if (!row) return ''
  if (titleField) {
    const value = row[`${titleField}_display`] ?? row[titleField]
    if (value !== undefined && value !== null && value !== '') return String(value)
  }
  const first = cardFields && cardFields[0]
  if (first) {
    const value = formatCardValue(row, first)
    if (value !== '-') return value
  }
  return String(row.display_name ?? row.name ?? row.code ?? row.application_no ?? row.id ?? '')
}

/** 按分组字段分桶（不排序，顺序由看板列声明决定）。 */
export function groupRowsByField(rows, field) {
  const groups = new Map()
  for (const row of rows || []) {
    if (!row || !field) continue
    const key = row[field]
    const bucket = groups.get(key)
    if (bucket) bucket.push(row)
    else groups.set(key, [row])
  }
  return groups
}

/**
 * 行级动作可用性：优先消费后端内联 available_actions（B11 单一事实源）；
 * 缺字段 ≠ 拒绝（兼容期回退允许，与 actionPolicyService 同口径）。
 */
export function isRowActionEnabled(row, actionId) {
  if (!actionId) return false
  const verdicts = row?.available_actions
  if (!verdicts || typeof verdicts !== 'object' || Array.isArray(verdicts)) return true
  const verdict = verdicts[String(actionId).toLowerCase()]
  if (!verdict || typeof verdict !== 'object') return true
  return verdict.enabled === true
}

// ---------------------------------------------------------------------------
// 日历：锚点 / 网格 / 事件落格（全部本地时间，避免 UTC 偏移导致跨天）
// ---------------------------------------------------------------------------

const ANCHOR_MONTH_RE = /^(\d{4})-(\d{2})$/
const ANCHOR_DAY_RE = /^(\d{4})-(\d{2})-(\d{2})$/

/** 当前时间的锚点（YYYY-MM） */
export function currentAnchor(now = new Date()) {
  const month = String(now.getMonth() + 1).padStart(2, '0')
  return `${now.getFullYear()}-${month}`
}

/** 归一化 URL `anchor`：支持 YYYY-MM / YYYY-MM-DD，非法回落当前月。 */
export function normalizeAnchor(value, now = new Date()) {
  const raw = Array.isArray(value) ? value[0] : value
  if (typeof raw !== 'string') return currentAnchor(now)
  const text = raw.trim()
  if (ANCHOR_MONTH_RE.test(text)) {
    const [, year, month] = text.match(ANCHOR_MONTH_RE)
    const monthNumber = Number(month)
    if (monthNumber >= 1 && monthNumber <= 12) return `${year}-${month}`
    return currentAnchor(now)
  }
  if (ANCHOR_DAY_RE.test(text)) {
    const [, year, month, day] = text.match(ANCHOR_DAY_RE)
    const date = new Date(Number(year), Number(month) - 1, Number(day))
    if (date.getFullYear() === Number(year) && date.getMonth() === Number(month) - 1
        && date.getDate() === Number(day)) {
      return `${year}-${month}-${day}`
    }
  }
  return currentAnchor(now)
}

function _anchorDate(anchor, now = new Date()) {
  const text = String(anchor || '')
  const dayMatch = text.match(ANCHOR_DAY_RE)
  if (dayMatch) {
    const date = new Date(Number(dayMatch[1]), Number(dayMatch[2]) - 1, Number(dayMatch[3]))
    if (date.getFullYear() === Number(dayMatch[1])
        && date.getMonth() === Number(dayMatch[2]) - 1
        && date.getDate() === Number(dayMatch[3])) {
      return date
    }
    return new Date(now.getFullYear(), now.getMonth(), 1)
  }
  const match = text.match(ANCHOR_MONTH_RE)
  if (!match) return new Date(now.getFullYear(), now.getMonth(), 1)
  return new Date(Number(match[1]), Number(match[2]) - 1, 1)
}

export function dateKey(value) {
  const date = value instanceof Date ? value : parseDateTime(value)
  if (!date) return ''
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${date.getFullYear()}-${month}-${day}`
}

/** 宽松解析后端时间（ISO / 'YYYY-MM-DD HH:mm:ss' / 时间戳）。 */
export function parseDateTime(value) {
  if (value === undefined || value === null || value === '') return null
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value
  if (typeof value === 'number') {
    const date = new Date(value)
    return Number.isNaN(date.getTime()) ? null : date
  }
  if (typeof value !== 'string') return null
  const text = value.trim().replace(' ', 'T')
  const date = new Date(text)
  return Number.isNaN(date.getTime()) ? null : date
}

function _startOfWeek(date) {
  const copy = new Date(date.getFullYear(), date.getMonth(), date.getDate())
  const weekday = (copy.getDay() + 6) % 7 // 周一 = 0
  copy.setDate(copy.getDate() - weekday)
  return copy
}

/** 月视图 6×7 网格（周一起始，含相邻月补齐日）。 */
export function buildMonthCells(anchor, now = new Date()) {
  const base = _anchorDate(anchor, now)
  const first = new Date(base.getFullYear(), base.getMonth(), 1)
  const start = _startOfWeek(first)
  const todayKey = dateKey(now)
  const cells = []
  for (let index = 0; index < 42; index += 1) {
    const date = new Date(start.getFullYear(), start.getMonth(), start.getDate() + index)
    const key = dateKey(date)
    cells.push({
      key,
      day: date.getDate(),
      inMonth: date.getMonth() === first.getMonth(),
      isToday: key === todayKey
    })
  }
  return cells
}

/** 周视图 7 格（锚点月首日所在周或今天所在周）。 */
export function buildWeekCells(anchor, now = new Date()) {
  const base = _anchorDate(anchor, now)
  const todayKey = dateKey(now)
  const start = _startOfWeek(base)
  const cells = []
  for (let index = 0; index < 7; index += 1) {
    const date = new Date(start.getFullYear(), start.getMonth(), start.getDate() + index)
    const key = dateKey(date)
    cells.push({
      key,
      day: date.getDate(),
      inMonth: true,
      isToday: key === todayKey
    })
  }
  return cells
}

/** 事件按「开始日期」落格；无日期的事件丢弃（不猜测）。 */
export function groupRowsByDate(rows, dateField) {
  const groups = new Map()
  for (const row of rows || []) {
    const date = parseDateTime(row?.[dateField])
    if (!date) continue
    const key = dateKey(date)
    const bucket = groups.get(key)
    if (bucket) bucket.push(row)
    else groups.set(key, [row])
  }
  return groups
}

/** 锚点位移：month ±1 月（返回 YYYY-MM）；week ±7 天（返回 YYYY-MM-DD，保留天）。 */
export function shiftAnchor(anchor, mode, delta, now = new Date()) {
  const base = _anchorDate(anchor, now)
  if (mode === 'week') {
    const next = new Date(base.getFullYear(), base.getMonth(), base.getDate() + 7 * delta)
    return dateKey(next)
  }
  const next = new Date(base.getFullYear(), base.getMonth() + delta, 1)
  return `${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, '0')}`
}

/** 视图内日期区间文案（本月 / 本周范围）。 */
export function calendarRangeLabel(anchor, mode, now = new Date()) {
  const base = _anchorDate(anchor, now)
  if (mode === 'week') {
    const start = _startOfWeek(base)
    const end = new Date(start.getFullYear(), start.getMonth(), start.getDate() + 6)
    return `${dateKey(start)} ~ ${dateKey(end)}`
  }
  return `${base.getFullYear()} 年 ${base.getMonth() + 1} 月`
}
