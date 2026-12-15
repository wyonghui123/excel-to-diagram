/**
 * [B2 §5.3 ②③ 2026-12-14] 日历视图（spec §6 A-6 / A-7）
 */
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import { ElInput } from 'element-plus'
import MetaCalendarView from '../MetaCalendarView.vue'

const rows = [
  { id: 1, application_id: 101, application_id_display: 'JA-2026-0101', round_no: 1, scheduled_start: '2026-12-15T10:00:00' },
  { id: 2, application_id: 102, application_id_display: 'JA-2026-0102', round_no: 2, scheduled_start: '2026-12-15 14:30:00' },
  { id: 3, application_id: 103, application_id_display: 'JA-2026-0103', round_no: 1, scheduled_start: '2026-12-20T09:00:00' }
]

function _mount(overrides = {}) {
  return mount(MetaCalendarView, {
    props: {
      rows,
      dateField: 'scheduled_start',
      endField: 'scheduled_end',
      titleField: 'application_id',
      defaultView: 'month',
      anchor: '2026-12',
      filterFields: [{ key: 'interviewer_id', title: '面试官', type: 'input' }],
      filters: {},
      ...overrides
    }
  })
}

describe('MetaCalendarView', () => {
  it('事件按 date_field 落到对应日期格（A-6）', () => {
    const wrapper = _mount()
    const cell = wrapper.find('[data-date="2026-12-15"]')
    expect(cell.exists()).toBe(true)
    const events = cell.findAll('[data-test="calendar-event"]')
    expect(events).toHaveLength(2)
    expect(events[0].text()).toContain('JA-2026-0101')
    expect(wrapper.find('[data-date="2026-12-20"]')
      .findAll('[data-test="calendar-event"]')).toHaveLength(1)
  })

  it('数据被截断时提示收窄筛选（B6）', () => {
    const wrapper = _mount({ total: 120 })
    const hint = wrapper.find('[data-test="calendar-truncated"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain('120')
    expect(_mount({ total: rows.length }).find('[data-test="calendar-truncated"]').exists())
      .toBe(false)
  })

  it('月/周 42/7 格，标题展示锚点区间', () => {
    const wrapper = _mount()
    expect(wrapper.findAll('[data-test="calendar-cell"]')).toHaveLength(42)
    expect(wrapper.find('[data-test="calendar-range"]').text()).toContain('2026 年 12 月')
  })

  it('筛选写回既有 filters（向上抛 filter-change，A-6）', async () => {
    const wrapper = _mount()
    const input = wrapper.findComponent(ElInput)
    input.vm.$emit('change', '7')
    expect(wrapper.emitted('filter-change')[0][0]).toEqual({ key: 'interviewer_id', value: '7' })
  })

  it('点击事件向上抛 event-click（详情走同一入口）', async () => {
    const wrapper = _mount()
    await wrapper.find('[data-test="calendar-event"]').trigger('click')
    expect(wrapper.emitted('event-click')[0][0]).toMatchObject({ id: 1 })
  })

  it('翻页/今天抛 anchor-change；周末视图切换抛 view-change', async () => {
    const wrapper = _mount()
    await wrapper.find('[data-test="calendar-next"]').trigger('click')
    expect(wrapper.emitted('anchor-change').pop()[0]).toBe('2027-01')
    await wrapper.find('[data-test="calendar-prev"]').trigger('click')
    expect(wrapper.emitted('anchor-change').pop()[0]).toBe('2026-11')

    const group = wrapper.findComponent({ name: 'ElRadioGroup' })
    group.vm.$emit('update:modelValue', 'week')
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('view-change')[0][0]).toBe('week')
    expect(wrapper.findAll('[data-test="calendar-cell"]')).toHaveLength(7)
  })

  it('周视图翻页按周位移且保留日期粒度；今天带日期锚点（D14-10）', async () => {
    const wrapper = _mount({ anchor: '2026-12-08', defaultView: 'week' })
    expect(wrapper.find('[data-test="calendar-range"]').text()).toContain('2026-12-07 ~ 2026-12-13')

    await wrapper.find('[data-test="calendar-next"]').trigger('click')
    expect(wrapper.emitted('anchor-change').pop()[0]).toBe('2026-12-15')

    await wrapper.find('[data-test="calendar-prev"]').trigger('click')
    expect(wrapper.emitted('anchor-change').pop()[0]).toBe('2026-12-01')

    await wrapper.find('[data-test="calendar-today"]').trigger('click')
    const todayAnchor = wrapper.emitted('anchor-change').pop()[0]
    expect(todayAnchor).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  })
})
