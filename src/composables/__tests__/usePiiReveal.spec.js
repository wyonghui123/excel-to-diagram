/**
 * usePiiReveal - PII 单次揭示单测（B2 §5.3 / D-PII-05）
 *
 * 契约：
 *  - 入参必须 object_type / field / record_id 正整数 / purpose_code / reason；
 *  - 明文只存在组件级状态，60 秒后自动复原，不写缓存；
 *  - 后端拒绝（无权限 / 限流 / 未声明目标）时原样回显 message，不写入明文。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

const authState = { hasPermission: vi.fn() }

vi.mock('@/stores/authStore', () => ({
  useAuthStore: () => authState
}))

const post = vi.fn()
vi.mock('@/utils/httpClient', () => ({
  apiV2: { post: (...args) => post(...args) }
}))

import { usePiiReveal, PII_REVEAL_VISIBLE_MS } from '@/composables/usePiiReveal'

/* eslint-disable max-lines-per-function -- 测试 describe 块按场景分组，可读性 > 单函数行数 */

const BASE = {
  objectType: 'candidate',
  recordId: 7,
  fieldKey: 'phone',
  purposeCode: 'onboarding_verification',
  reason: '入职核验'
}

describe('usePiiReveal', () => {
  beforeEach(() => {
    post.mockReset()
    authState.hasPermission.mockReset()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('canReveal 由权限码决定，缺省一律 false', () => {
    const { canReveal } = usePiiReveal()
    authState.hasPermission.mockReturnValue(true)
    expect(canReveal('candidate:sensitive_read')).toBe(true)
    expect(canReveal('')).toBe(false)
    expect(canReveal(null)).toBe(false)
    expect(authState.hasPermission).toHaveBeenCalledTimes(1)
  })

  it('揭示成功：按契约传参并保留明文', async () => {
    post.mockResolvedValue({ success: true, data: { value: '13800138000', expires_in: 0 } })
    const { reveal, getRevealed } = usePiiReveal()

    const res = await reveal(BASE)

    expect(post).toHaveBeenCalledWith('/person/pii/reveal', {
      object_type: 'candidate',
      field: 'phone',
      record_id: 7,
      purpose_code: 'onboarding_verification',
      reason: '入职核验'
    })
    expect(res).toEqual({ success: true, value: '13800138000' })
    expect(getRevealed('candidate', 7, 'phone')).toBe('13800138000')
  })

  it('明文到期自动复原为 null（不落缓存）', async () => {
    vi.useFakeTimers()
    post.mockResolvedValue({ success: true, data: { value: '13800138000' } })
    const { reveal, getRevealed } = usePiiReveal()

    await reveal(BASE)
    expect(getRevealed('candidate', 7, 'phone')).toBe('13800138000')

    vi.advanceTimersByTime(PII_REVEAL_VISIBLE_MS)
    expect(getRevealed('candidate', 7, 'phone')).toBeNull()
  })

  it('后端拒绝：回显 message 且不写入明文', async () => {
    post.mockResolvedValue({ success: false, message: '您没有该字段的解密权限', businessCode: 'PII_FORBIDDEN' })
    const { reveal, getRevealed } = usePiiReveal()

    const res = await reveal(BASE)

    expect(res.success).toBe(false)
    expect(res.message).toBe('您没有该字段的解密权限')
    expect(res.code).toBe('PII_FORBIDDEN')
    expect(getRevealed('candidate', 7, 'phone')).toBeNull()
  })

  it('记录未保存（recordId 非正整数）不发请求', async () => {
    const { reveal } = usePiiReveal()

    const res = await reveal({ ...BASE, recordId: 'new' })

    expect(post).not.toHaveBeenCalled()
    expect(res.success).toBe(false)
  })

  it('hide / clearAll 立即复原', async () => {
    post.mockResolvedValue({ success: true, data: { value: '13800138000' } })
    const { reveal, getRevealed, hide, clearAll } = usePiiReveal()

    await reveal(BASE)
    hide('candidate', 7, 'phone')
    expect(getRevealed('candidate', 7, 'phone')).toBeNull()

    await reveal(BASE)
    clearAll()
    expect(getRevealed('candidate', 7, 'phone')).toBeNull()
  })
})
