import { describe, it, expect, vi, beforeEach } from 'vitest'

const { get } = vi.hoisted(() => ({
  get: vi.fn(() => Promise.resolve({ success: true, data: {} }))
}))
vi.mock('@/utils/httpClient', () => ({ apiV1: { get } }))

import { fetchTaskBoard, normalizeBoardResponse } from '@/services/domain/X1/taskBoardService'

describe('taskBoardService fetchTaskBoard', () => {
  beforeEach(() => get.mockClear())

  it('移动端 scope/sort/作业区/分页透传', async () => {
    await fetchTaskBoard({
      scope: 'mine', sort: 'location', workAreaId: 7, page: 2, pageSize: 20
    })
    const url = get.mock.calls[0][0]
    expect(url).toContain('scope=mine')
    expect(url).toContain('sort=location')
    expect(url).toContain('work_area_id=7')
    expect(url).toContain('page=2')
    expect(url).toContain('page_size=20')
  })

  it('任务类型白名单以逗号拼接，空数组不拼接', async () => {
    await fetchTaskBoard({ taskKinds: ['wms_pick', 'wms_move'] })
    expect(get.mock.calls[0][0]).toContain('task_kinds=wms_pick%2Cwms_move')

    await fetchTaskBoard({ taskKinds: [] })
    expect(get.mock.calls[1][0]).not.toContain('task_kinds')
  })

  it('空值不拼接查询参数', async () => {
    await fetchTaskBoard({ scope: undefined, workAreaId: '', sort: null })
    expect(get.mock.calls[0][0]).toBe('/task-board?page=1&page_size=50')
  })
})

describe('taskBoardService normalizeBoardResponse', () => {
  it('归一正常响应', () => {
    const res = {
      success: true,
      data: { items: [{ task_id: 't-1' }], total: 3, page: 1, page_size: 50 }
    }
    expect(normalizeBoardResponse(res)).toEqual({
      items: [{ task_id: 't-1' }], total: 3, page: 1, pageSize: 50
    })
  })

  it('失败 / 空一律兜底空结构', () => {
    expect(normalizeBoardResponse(null)).toEqual(
      { items: [], total: 0, page: 1, pageSize: 50 })
    expect(normalizeBoardResponse({ success: false })).toEqual(
      { items: [], total: 0, page: 1, pageSize: 50 })
    expect(normalizeBoardResponse({ success: true, data: { items: null } })).toEqual(
      { items: [], total: 0, page: 1, pageSize: 50 })
  })
})
