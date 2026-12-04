import { describe, expect, it } from 'vitest'
import {
  RESULT_ENTRY_PROVIDERS,
  resolveResultEntry
} from '@/adapters/work/resultEntryProviders'

describe('resultEntryProviders.resolveResultEntry', () => {
  it('结论型 / 完成型均已注册', () => {
    expect(resolveResultEntry('conclusion')).toBe(RESULT_ENTRY_PROVIDERS.conclusion)
    expect(resolveResultEntry('completion')).toBe(RESULT_ENTRY_PROVIDERS.completion)
  })

  it('未知 / 缺失 kind 返回 null（fail-closed）', () => {
    expect(resolveResultEntry('bogus')).toBeNull()
    expect(resolveResultEntry(undefined)).toBeNull()
    expect(resolveResultEntry(null)).toBeNull()
    expect(resolveResultEntry('')).toBeNull()
  })
})

describe('resultEntryProviders.conclusion', () => {
  const provider = RESULT_ENTRY_PROVIDERS.conclusion

  it('结论必选，备注按结论要求', () => {
    const entry = { kind: 'conclusion', note_required_for: ['CONDITIONAL'] }
    expect(provider.canSubmit({ form: { conclusion: '' }, entry })).toBe(false)
    expect(provider.canSubmit({ form: { conclusion: 'PASS' }, entry })).toBe(true)
    expect(provider.canSubmit({
      form: { conclusion: 'CONDITIONAL' }, entry
    })).toBe(false)
    expect(provider.canSubmit({
      form: { conclusion: 'CONDITIONAL', note: '需复验' }, entry
    })).toBe(true)
  })

  it('resultOf 规范化结论与备注', () => {
    expect(provider.resultOf({ form: { conclusion: 'PASS', note: '  正常  ' } }))
      .toEqual({ conclusion: 'PASS', note: '正常' })
  })

  it('提示选择验收结论', () => {
    expect(provider.finishText).toBe('请选择验收结论')
  })
})

describe('resultEntryProviders.completion', () => {
  const provider = RESULT_ENTRY_PROVIDERS.completion

  it('备注可选，始终可提交', () => {
    expect(provider.canSubmit()).toBe(true)
    expect(provider.canSubmit({ form: {} })).toBe(true)
  })

  it('resultOf 只产出规范化备注', () => {
    expect(provider.resultOf({ form: { note: '  已更换滤芯 ' } }))
      .toEqual({ note: '已更换滤芯' })
    expect(provider.resultOf({})).toEqual({ note: '' })
  })

  it('提示填写完成备注', () => {
    expect(provider.finishText).toBe('填写完成备注（可选）')
  })
})