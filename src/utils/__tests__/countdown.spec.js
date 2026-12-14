/**
 * countdown 单测（B2 §5.3）：日期差与文案分级，纯函数无副作用。
 */
import { describe, it, expect } from 'vitest'
import { diffDays, formatCountdown, parseDateOnly } from '@/utils/countdown'

const BASE = new Date(2026, 11, 14) // 2026-12-14

describe('countdown / parseDateOnly', () => {
  it('解析 YYYY-MM-DD 为本地零点', () => {
    const date = parseDateOnly('2026-12-20')
    expect(date.getFullYear()).toBe(2026)
    expect(date.getMonth()).toBe(11)
    expect(date.getDate()).toBe(20)
    expect(date.getHours()).toBe(0)
  })

  it('空值 / 非法值返回 null', () => {
    expect(parseDateOnly('')).toBeNull()
    expect(parseDateOnly(null)).toBeNull()
    expect(parseDateOnly('not-a-date')).toBeNull()
  })
})

describe('countdown / diffDays', () => {
  it('按自然日计算，忽略时分秒', () => {
    expect(diffDays('2026-12-20', BASE)).toBe(6)
    expect(diffDays('2026-12-14', new Date(2026, 11, 14, 23, 59))).toBe(0)
    expect(diffDays('2026-12-10', BASE)).toBe(-4)
  })
})

describe('countdown / formatCountdown', () => {
  it('未到期：> 阈值 normal，<= 阈值 warning', () => {
    expect(formatCountdown('2026-12-20', { warning_days: 3 }, BASE))
      .toEqual({ text: '剩 6 天', level: 'normal' })
    expect(formatCountdown('2026-12-17', { warning_days: 3 }, BASE))
      .toEqual({ text: '剩 3 天', level: 'warning' })
  })

  it('今天到期 / 已过期按 danger', () => {
    expect(formatCountdown('2026-12-14', {}, BASE)).toEqual({ text: '今天到期', level: 'danger' })
    expect(formatCountdown('2026-12-11', {}, BASE)).toEqual({ text: '已过期 3 天', level: 'danger' })
  })

  it('缺省阈值 3 天', () => {
    expect(formatCountdown('2026-12-16', {}, BASE).level).toBe('warning')
  })

  it('空值 / 非法值展示 -', () => {
    expect(formatCountdown('', {}, BASE)).toEqual({ text: '-', level: 'muted' })
    expect(formatCountdown('bad', {}, BASE)).toEqual({ text: '-', level: 'muted' })
  })
})
