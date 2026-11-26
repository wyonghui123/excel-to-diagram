import { describe, it, expect } from 'vitest'
import { normalizeBoardResponse } from '../taskBoardService'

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
