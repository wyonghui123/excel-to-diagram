import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/utils/httpClient', () => {
  const makeNamespace = () => ({
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
  })
  return { apiRoot: makeNamespace(), apiV1: makeNamespace(), apiV2: makeNamespace() }
})

import { apiV2 } from '@/utils/httpClient'
import { runAction } from '@/services/meta/metaResourceService'

beforeEach(() => {
  vi.clearAllMocks()
})

describe('runAction http.body 声明式映射（K10a）', () => {
  it('行级动作按 http.body 从行数据取主键', async () => {
    apiV2.post.mockResolvedValue({ success: true, data: { id: 1 } })

    const result = await runAction({
      id: 'execute',
      http: {
        method: 'post',
        url: '/api/v2/action/case.execute_action',
        body: { action_id: 'id' },
      },
    }, { row: { id: 7, status: 'approved' } })

    expect(result.ok).toBe(true)
    expect(apiV2.post).toHaveBeenCalledWith(
      '/action/case.execute_action',
      { action_id: 7 },
    )
  })

  it('显式 body 优先于 http.body', async () => {
    apiV2.post.mockResolvedValue({ success: true })

    await runAction({
      http: { method: 'post', url: '/action/demo.do', body: { row_id: 'id' } },
    }, { row: { id: 7 }, body: { row_id: 99 } })

    expect(apiV2.post).toHaveBeenCalledWith('/action/demo.do', { row_id: 99 })
  })

  it('未声明 body 时按空对象发送（不伪造字段）', async () => {
    apiV2.post.mockResolvedValue({ success: true })

    await runAction({
      http: { method: 'post', url: '/action/demo.do' },
    }, { row: { id: 7 } })

    expect(apiV2.post).toHaveBeenCalledWith('/action/demo.do', {})
  })
})
