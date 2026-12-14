/**
 * cellRenderers - 列表单元格渲染器注册表（N2，2026-12-14）
 *
 * 契约：`ui_view_config.list.columns[].renderer` 命中本注册表的 id 时，替代
 * `MetaListTableCell` 的默认渲染；未声明 / 未命中 ⇒ `resolveCellRenderer` 返回 null，
 * 组件走原 v-if 链，DOM 与历史逐字一致（零回归）。
 *
 * 边界：只负责「展示形态」，不取数、不发请求、不改可编辑性；
 *       页面私有交互仍走 `cell-*` 具名插槽（插槽优先级更高）。
 *
 * 内置：status / progress / money / percent / datetime / countdown。
 * 未内置 link / diff：`link` 已由 `column.link` + 业务键链接覆盖；`diff` 缺双值契约，
 * 待有真实消费方再设计，避免先造语义。
 */
import { h } from 'vue'
import { ElProgress, ElTag } from 'element-plus'
import { formatCountdown } from '@/utils/countdown'
import { evalCondition } from '@/utils/conditionDict'

const registry = new Map()

function normalizeId(id) {
  return String(id || '').trim()
}

export function registerCellRenderer(id, component) {
  const key = normalizeId(id)
  if (!key) return false
  if (typeof component !== 'function' && typeof component !== 'object') return false
  registry.set(key, component)
  return true
}

export function resolveCellRenderer(id) {
  const key = normalizeId(id)
  if (!key) return null
  return registry.get(key) || null
}

/**
 * 带闸门的解析：只有调用方显式开启（`enabled=true`）且列声明了 renderer 时才返回渲染器。
 * 闸门默认关闭，保证 SearchHelpDialog / 详情子表 / AssignmentDialog 等复用方零影响。
 */
export function resolveCellRendererFor(column, enabled) {
  if (!enabled) return null
  if (!column || typeof column.renderer !== 'string' || !column.renderer) return null
  return resolveCellRenderer(column.renderer)
}

export function listCellRenderers() {
  return Array.from(registry.keys())
}

// ---------------- 展示辅助（导出便于单测）----------------

export function enumLabel(column, value) {
  const list = column?.enum_values || []
  const hit = list.find(item => String(item.value) === String(value))
  if (hit) return hit.label ?? hit.name ?? String(value)
  return value === null || value === undefined ? '-' : String(value)
}

export function badgeType(column, value) {
  const key = value === null || value === undefined ? '' : String(value).toLowerCase()
  return column?.badge_colors?.[key] || 'primary'
}

export function formatMoney(value, options = {}) {
  if (value === null || value === undefined || value === '') return '-'
  const num = Number(value)
  if (Number.isNaN(num)) return String(value)
  const digits = Number.isInteger(options.digits) ? options.digits : 2
  const text = num.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
  return `${options.prefix || ''}${text}`
}

/** 默认把值当 0..1 的比率；`options.raw === true` 时按已是百分数处理 */
export function formatPercent(value, options = {}) {
  if (value === null || value === undefined || value === '') return '-'
  const num = Number(value)
  if (Number.isNaN(num)) return String(value)
  const digits = Number.isInteger(options.digits) ? options.digits : 1
  const pct = options.raw === true ? num : num * 100
  return `${pct.toFixed(digits)}%`
}

export function formatDateTime(value) {
  if (value === null || value === undefined || value === '') return '-'
  const date = new Date(String(value).replace(' ', 'T'))
  if (Number.isNaN(date.getTime())) return String(value)
  const pad = (n) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} `
    + `${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function progressPercent(value, options = {}) {
  const num = Number(value)
  if (!Number.isFinite(num)) return 0
  const max = Number(options.max) || 100
  const pct = options.ratio === true ? num * 100 : (num / max) * 100
  return Math.max(0, Math.min(100, Math.round(pct)))
}

// ---------------- 内置渲染器 ----------------

const StatusRenderer = (props) => {
  const { value, column } = props
  if (value === null || value === undefined || value === '') {
    return h('span', { class: 'cell-renderer-empty' }, '-')
  }
  return h(
    ElTag,
    { type: badgeType(column, value), size: 'small', effect: 'light' },
    () => enumLabel(column, value),
  )
}

const ProgressRenderer = (props) => {
  const pct = progressPercent(props.value, props.column?.renderer_options)
  return h('div', { class: 'cell-renderer-progress' }, [
    h(ElProgress, { percentage: pct, strokeWidth: 8, showText: false }),
    h('span', { class: 'cell-renderer-progress__text' }, `${pct}%`),
  ])
}

const MoneyRenderer = (props) => h(
  'span',
  { class: 'cell-renderer-money' },
  formatMoney(props.value, props.column?.renderer_options),
)

const PercentRenderer = (props) => h(
  'span',
  { class: 'cell-renderer-percent' },
  formatPercent(props.value, props.column?.renderer_options),
)

const DateTimeRenderer = (props) => h(
  'span',
  { class: 'cell-renderer-datetime' },
  formatDateTime(props.value),
)

/**
 * 倒计时（B2 §5.3）：`renderer_options.active_when` 未命中时退化为原值，
 * 避免「已接受/已撤回」的 Offer 还显示「剩 N 天」。
 */
const COUNTDOWN_COLORS = {
  danger: 'var(--el-color-danger)',
  warning: 'var(--el-color-warning)',
}

const CountdownRenderer = (props) => {
  const { value, row, column } = props
  const options = column?.renderer_options || {}
  if (options.active_when && row && !evalCondition(options.active_when, row)) {
    return h(
      'span',
      { class: 'cell-renderer-countdown' },
      value === null || value === undefined || value === '' ? '-' : String(value),
    )
  }
  const { text, level } = formatCountdown(value, options)
  const style = COUNTDOWN_COLORS[level] ? { color: COUNTDOWN_COLORS[level] } : undefined
  return h(
    'span',
    { class: `cell-renderer-countdown cell-renderer-countdown--${level}`, style },
    text,
  )
}

registerCellRenderer('status', StatusRenderer)
registerCellRenderer('progress', ProgressRenderer)
registerCellRenderer('money', MoneyRenderer)
registerCellRenderer('percent', PercentRenderer)
registerCellRenderer('datetime', DateTimeRenderer)
registerCellRenderer('countdown', CountdownRenderer)
