import { describe, expect, it } from 'vitest'
import { errorCopy } from '../errorCopy'

describe('errorCopy', () => {
  it('已知错误码返回「怎么办」文案', () => {
    expect(errorCopy('TASK_QTY_EXCEEDED')).toContain('剩余数量以内')
    expect(errorCopy('NETWORK_ERROR')).toContain('网络')
    expect(errorCopy('TASK_EXCEPTION_OPEN')).toContain('待处理')
  })

  it('未知错误码优先使用服务端 message', () => {
    expect(errorCopy('SOME_NEW_CODE', '服务端说明')).toBe('服务端说明')
  })

  it('未知错误码无 message 时给通用兜底', () => {
    expect(errorCopy('SOME_NEW_CODE')).toContain('请重试')
  })

  it('无错误码时使用 fallback 或通用兜底', () => {
    expect(errorCopy('', '原始错误')).toBe('原始错误')
    expect(errorCopy()).toBe('操作失败，请重试。')
  })
})