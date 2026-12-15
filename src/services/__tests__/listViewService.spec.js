/**
 * [B2 §5.3 ②③ 2026-12-14] listViewService 纯函数契约
 *
 * 覆盖 spec §6：A-3（列顺序/计数）、A-7（锚点归一）、A-10（掩码值直接用）、
 * B11（行级可用性只消费 available_actions）。
 */
import { describe, it, expect } from 'vitest'
import {
  formatCardValue,
  groupRowsByDate,
  groupRowsByField,
  isRowActionEnabled,
  normalizeAnchor,
  resolveBoardColumns,
  resolveCardFields,
  resolveListViews,
  shiftAnchor,
  buildMonthCells,
  buildWeekCells,
  calendarRangeLabel
} from '@/services/meta/listViewService'

const columns = [
  {
    prop: 'stage',
    label: '阶段',
    enum_values: [
      { value: 'APPLIED', label: '已投递' },
      { value: 'SCREENING', label: '筛选中' },
      { value: 'HIRED', label: '已入职' }
    ]
  },
  { prop: 'candidate_id', label: '候选人' },
  { prop: 'applied_at', label: '投递时间', type: 'datetime' }
]

describe('resolveListViews', () => {
  it('未声明 views ⇒ 恒 table 且 hasViews=false', () => {
    expect(resolveListViews({})).toEqual({
      default: 'table', enabled: ['table'], board: null, calendar: null, hasViews: false
    })
  })

  it('非法 default 回落 table；非声明模式被过滤', () => {
    const views = resolveListViews({
      list: { views: { default: 'gantt', enabled: ['table', 'gantt', 'board'], board: {} } }
    })
    expect(views.enabled).toEqual(['table', 'board'])
    expect(views.default).toBe('table')
    expect(views.hasViews).toBe(true)
  })
})

describe('resolveBoardColumns', () => {
  it('列顺序 = 枚举声明顺序（不重排）', () => {
    const result = resolveBoardColumns(columns, 'stage')
    expect(result.map((item) => item.value)).toEqual(['APPLIED', 'SCREENING', 'HIRED'])
  })

  it('column_order 仅覆盖枚举顺序，未列出的按原序追加', () => {
    const result = resolveBoardColumns(columns, 'stage', ['HIRED', 'APPLIED'])
    expect(result.map((item) => item.value)).toEqual(['HIRED', 'APPLIED', 'SCREENING'])
  })

  it('分组字段不存在 ⇒ 空列（不猜测）', () => {
    expect(resolveBoardColumns(columns, 'nope')).toEqual([])
  })
})

describe('resolveCardFields / formatCardValue', () => {
  it('卡片字段按声明顺序引用既有列', () => {
    const fields = resolveCardFields(columns, ['applied_at', 'candidate_id', 'ghost'])
    expect(fields.map((item) => item.prop)).toEqual(['applied_at', 'candidate_id'])
    expect(fields[1].label).toBe('候选人')
  })

  it('枚举值映射 label；掩码值原样展示（不二次脱敏）', () => {
    const stageField = resolveCardFields(columns, ['stage'])[0]
    expect(formatCardValue({ stage: 'SCREENING' }, stageField)).toBe('筛选中')
    expect(formatCardValue({ candidate_id: '王**' }, { prop: 'candidate_id' })).toBe('王**')
    expect(formatCardValue({ candidate_id: '' }, { prop: 'candidate_id' })).toBe('-')
  })

  it('外键列优先展示后端下发的 display / name（与表格同口径）', () => {
    const field = { prop: 'candidate_id' }
    expect(formatCardValue({ candidate_id: 7, candidate_id_display: '李四' }, field)).toBe('李四')
    expect(formatCardValue({ candidate_id: 7, candidate_name: '王五' }, field)).toBe('王五')
    expect(formatCardValue({ candidate_id: 7 }, field)).toBe('7')
  })
})

describe('groupRowsByField', () => {
  it('按分组字段分桶，保持行顺序', () => {
    const groups = groupRowsByField(
      [{ stage: 'APPLIED' }, { stage: 'SCREENING' }, { stage: 'APPLIED' }], 'stage')
    expect(groups.get('APPLIED')).toHaveLength(2)
    expect(groups.get('SCREENING')).toHaveLength(1)
  })
})

describe('isRowActionEnabled（B11：后端 available_actions 单一事实源）', () => {
  it('后端判定优先；缺字段不等于拒绝', () => {
    expect(isRowActionEnabled({ available_actions: { move_stage: { enabled: false } } },
      'move_stage')).toBe(false)
    expect(isRowActionEnabled({ available_actions: { move_stage: { enabled: true } } },
      'move_stage')).toBe(true)
    expect(isRowActionEnabled({ available_actions: {} }, 'move_stage')).toBe(true)
    expect(isRowActionEnabled({}, 'move_stage')).toBe(true)
    expect(isRowActionEnabled({}, '')).toBe(false)
  })
})

describe('日历锚点 / 网格 / 落格', () => {
  it('接受 YYYY-MM 与 YYYY-MM-DD，非法回落当前月', () => {
    expect(normalizeAnchor('2026-12')).toBe('2026-12')
    // D14-10：周视图需要日期粒度，合法 YYYY-MM-DD 必须保留天
    expect(normalizeAnchor('2026-12-31')).toBe('2026-12-31')
    expect(normalizeAnchor('2026-13')).toBe(normalizeAnchor(''))
    expect(normalizeAnchor('2026-02-30')).toBe(normalizeAnchor(''))
    expect(normalizeAnchor(undefined, new Date(2026, 0, 15))).toBe('2026-01')
  })

  it('月网格 42 格、周一起始、标记今天', () => {
    const cells = buildMonthCells('2026-12', new Date(2026, 11, 14))
    expect(cells).toHaveLength(42)
    // 2026-12-01 是周二 ⇒ 网格首格为 2026-11-30（周一）
    expect(cells[0].key).toBe('2026-11-30')
    expect(cells.find((cell) => cell.isToday).key).toBe('2026-12-14')
  })

  it('事件按开始日期落格；无日期事件丢弃', () => {
    const groups = groupRowsByDate([
      { id: 1, scheduled_start: '2026-12-15T10:00:00' },
      { id: 2, scheduled_start: '2026-12-15 14:30:00' },
      { id: 3, scheduled_start: null }
    ], 'scheduled_start')
    expect(groups.get('2026-12-15')).toHaveLength(2)
    expect(groups.size).toBe(1)
  })

  it('月/周位移', () => {
    expect(shiftAnchor('2026-12', 'month', -1)).toBe('2026-11')
    expect(shiftAnchor('2026-12', 'month', 1)).toBe('2027-01')
    // 月位移以月首日为基准，31 号不会溢出到下下月
    expect(shiftAnchor('2026-01-31', 'month', 1)).toBe('2026-02')
    // 周位移返回 YYYY-MM-DD 且不丢天（锚点为月时按该月 1 号起算）
    expect(shiftAnchor('2026-12', 'week', 1)).toBe('2026-12-08')
    expect(shiftAnchor('2026-12', 'week', -1)).toBe('2026-11-24')
    expect(shiftAnchor('2026-12-08', 'week', 1)).toBe('2026-12-15')
    expect(shiftAnchor('2026-12-08', 'week', -1)).toBe('2026-12-01')
    expect(shiftAnchor('2026-12-29', 'week', 1)).toBe('2027-01-05')
  })

  it('周模式锚点带日期时范围按该日所在周解析（D14-10）', () => {
    const cells = buildWeekCells('2026-12-10', new Date(2026, 11, 15))
    expect(cells).toHaveLength(7)
    expect(cells[0].key).toBe('2026-12-07')
    expect(cells[6].key).toBe('2026-12-13')
    expect(calendarRangeLabel('2026-12-10', 'week')).toBe('2026-12-07 ~ 2026-12-13')
  })
})
