import { describe, it, expect, vi, beforeEach } from 'vitest'

const mocks = vi.hoisted(() => ({
  clearAll: vi.fn().mockResolvedValue(true),
  reset: vi.fn()
}))

vi.mock('@/services/platform/offlineQueue', () => ({
  getOfflineQueue: () => ({ clearAll: mocks.clearAll }),
  resetOfflineQueue: mocks.reset
}))

import { clearRfLocalState } from '@/services/platform/rfLocalState'

describe('rfLocalState', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.clearAllMocks()
  })

  it('登出清空 RF 草稿 / token，保留无关本地键', async () => {
    localStorage.setItem('rf:progress:3:7:T1', '{"v":1}')
    localStorage.setItem('rf:progress:3:7:T2', '{"v":1}')
    localStorage.setItem('rf:token:3:7:T1', 'tok-1')
    localStorage.setItem('other:key', 'keep')

    await clearRfLocalState()

    expect(Object.keys(localStorage)).toEqual(['other:key'])
    expect(mocks.clearAll).toHaveBeenCalledTimes(1)
    expect(mocks.reset).toHaveBeenCalledTimes(1)
  })

  it('离线队列清理失败不阻断登出', async () => {
    mocks.clearAll.mockRejectedValueOnce(new Error('IndexedDB 不可用'))
    localStorage.setItem('rf:token:3:7:T1', 'tok-1')

    await expect(clearRfLocalState()).resolves.toBeUndefined()
    expect(localStorage.getItem('rf:token:3:7:T1')).toBeNull()
  })
})