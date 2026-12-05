/**
 * AnalyticsBoard 组件单测：请求预算、四态、小计渲染、下钻事件
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))

vi.mock('@/services/integration/analyticsService', async () => {
  const actual = await vi.importActual('@/services/integration/analyticsService')
  return { ...actual, getModel: vi.fn(), queryOlap: vi.fn() }
})

import AnalyticsBoard from '@/components/analytics/AnalyticsBoard.vue'
import { getModel, queryOlap } from '@/services/integration/analyticsService'

const MODEL = {
  dimensions: [
    { id: 'basis', display_name: '口径' },
    { id: 'bucket', display_name: '账龄桶' },
  ],
  measures: [
    { id: 'open_amount', display_name: '未开票金额', format: '#,##0.00' },
  ],
}

function okResponse(rows, meta = {}) {
  return { success: true, data: rows, meta: { limit: 100, truncated: false, ...meta } }
}

function mockLevels({ totals = { open_amount: 100 }, first = [], details = [] } = {}) {
  queryOlap.mockImplementation((objectType, payload) => {
    if (!payload.dimensions.length) return Promise.resolve(okResponse([totals]))
    if (payload.dimensions.length === 1) return Promise.resolve(okResponse(first))
    return Promise.resolve(okResponse(details))
  })
}

function mountBoard(props = {}) {
  return mount(AnalyticsBoard, {
    props: {
      objectType: 'supplier_uninvoiced_line',
      board: { default_dimensions: ['basis', 'bucket'], default_measures: ['open_amount'] },
      ...props,
    },
    global: { stubs: { AnalyticsChart: true } },
  })
}

describe('AnalyticsBoard', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    getModel.mockResolvedValue({ success: true, data: MODEL })
  })

  it('首屏请求数 = 维度数 + 1，并渲染 KPI、小计行', async () => {
    mockLevels({
      totals: { open_amount: 100 },
      first: [{ basis: 'X', open_amount: 100 }],
      details: [
        { basis: 'X', bucket: 'b1', open_amount: 40 },
        { basis: 'X', bucket: 'b2', open_amount: 60 },
      ],
    })
    const wrapper = mountBoard()
    await flushPromises()

    // 2 个维度 → 合计 + 一级 + 全维度 = 3 次聚合请求
    expect(queryOlap).toHaveBeenCalledTimes(3)
    expect(queryOlap.mock.calls[0][1].dimensions).toEqual([])

    expect(wrapper.text()).toContain('未开票金额')
    expect(wrapper.text()).toContain('100.00')
    expect(wrapper.findAll('tbody tr')).toHaveLength(3) // 2 明细 + 1 小计
    expect(wrapper.text()).toContain('小计')
  })

  it('任一请求失败则整块报错，不展示半截数据', async () => {
    queryOlap.mockImplementation((objectType, payload) => {
      if (!payload.dimensions.length) return Promise.resolve(okResponse([{ open_amount: 100 }]))
      return Promise.resolve({
        success: false, code: 'TENANT_UNSAFE', message: '租户上下文缺失', traceId: 't-9',
      })
    })
    const wrapper = mountBoard()
    await flushPromises()

    expect(wrapper.text()).toContain('租户上下文缺失')
    expect(wrapper.findAll('tbody tr')).toHaveLength(0)
    const errors = wrapper.emitted('error')
    expect(errors[0][0]).toMatchObject({ code: 'TENANT_UNSAFE', traceId: 't-9' })
  })

  it('合计全为 0 时区分「被过滤光」空态', async () => {
    mockLevels({ totals: { open_amount: 0 }, first: [], details: [] })
    const wrapper = mountBoard()
    await flushPromises()

    expect(wrapper.text()).toContain('当前筛选条件无匹配数据')
  })

  it('无任何数据时展示「暂无数据」', async () => {
    mockLevels({ totals: null })
    const wrapper = mountBoard()
    await flushPromises()

    expect(wrapper.text()).toContain('暂无数据')
  })

  it('点击明细单元格触发 drill，小计行不触发', async () => {
    mockLevels({
      first: [{ basis: 'X', open_amount: 100 }],
      details: [{ basis: 'X', bucket: 'b1', open_amount: 100 }],
    })
    const wrapper = mountBoard()
    await flushPromises()

    const cells = wrapper.findAll('td.analytics-table__cell--drillable')
    await cells[0].trigger('click')

    const drills = wrapper.emitted('drill')
    expect(drills).toHaveLength(1)
    expect(drills[0][0]).toMatchObject({ dimension: 'basis', value: 'X' })
  })

  it('drillTo 返回路由时走 router.push 而非 drill 事件', async () => {
    mockLevels({
      first: [{ basis: 'X', open_amount: 100 }],
      details: [{ basis: 'X', bucket: 'b1', open_amount: 100 }],
    })
    const drillTo = vi.fn(() => ({ name: 'ObjectDetail', params: { objectType: 'bo' } }))
    const wrapper = mountBoard({ drillTo })
    await flushPromises()

    const cells = wrapper.findAll('td.analytics-table__cell--drillable')
    await cells[0].trigger('click')

    expect(drillTo).toHaveBeenCalledWith(expect.any(Object), 'basis')
    expect(wrapper.emitted('drill')).toBeUndefined()
  })
})