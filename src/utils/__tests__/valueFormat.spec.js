import { describe, it, expect } from 'vitest'
import {
  EMPTY_TEXT,
  formatBySpec,
  formatDate,
  formatDateTime,
  formatDurationSeconds,
  formatFixed,
  formatMoney,
  formatNumber,
  formatQty,
  formatRate,
  formatUom,
} from '../valueFormat'

describe('valueFormat 唯一格式化实现（T9）', () => {
  it('空值统一占位', () => {
    expect(formatNumber(null)).toBe(EMPTY_TEXT)
    expect(formatMoney(undefined)).toBe(EMPTY_TEXT)
    expect(formatQty('')).toBe(EMPTY_TEXT)
  })

  it('按 Excel 数值模式格式化', () => {
    expect(formatNumber(1234.5, { pattern: '#,##0' })).toBe('1,235')
    expect(formatNumber(1234.5, { pattern: '#,##0.00' })).toBe('1,234.50')
    expect(formatNumber(1234.5, { pattern: '#,##0.###' })).toBe('1,234.5')
  })

  it('非数值原样返回（number）/ 占位（money/qty）', () => {
    expect(formatNumber('abc')).toBe('abc')
    expect(formatMoney('abc')).toBe(EMPTY_TEXT)
    expect(formatQty('abc')).toBe(EMPTY_TEXT)
  })

  it('金额：千分位 + 固定小数 + 可选币种', () => {
    expect(formatMoney(1234.5)).toBe('1,234.50')
    expect(formatMoney(1234.5, { currency: 'CNY' })).toBe('CNY 1,234.50')
  })

  it('固定小数位（存量 toFixed 口径）', () => {
    expect(formatFixed(12.3)).toBe('12.30')
    expect(formatFixed(null)).toBe('-')
    expect(formatFixed(12.3, 1)).toBe('12.3')
  })

  it('数量：千分位且最多 4 位小数', () => {
    expect(formatQty(1200.5)).toBe('1,200.5')
    expect(formatQty(0.123456)).toBe('0.1235')
  })

  it('税率：小数 / 百分比两种口径', () => {
    expect(formatRate(0.13)).toBe('0.1300')
    expect(formatRate(0.13, { asPercent: true, decimals: 2 })).toBe('13.00%')
  })

  it('计量单位拼接', () => {
    expect(formatUom(1200, 'kg')).toBe('1,200 kg')
    expect(formatUom(1200)).toBe('1,200')
  })

  it('日期 / 日期时间', () => {
    expect(formatDate('2026-12-04T10:20:30')).toBe('2026-12-04')
    expect(formatDate('')).toBe('')
    expect(formatDateTime('2026-12-04T10:20:30')).toBe('2026-12-04 10:20:30')
    expect(formatDateTime('2026-12-04T10:20')).toBe('2026-12-04 10:20')
    expect(formatDateTime('2026-12-04')).toBe('2026-12-04')
  })

  it('秒数可读化', () => {
    expect(formatDurationSeconds(3723)).toBe('1h 2m 3s')
    expect(formatDurationSeconds(45)).toBe('45s')
  })

  it('ui_view_config format 词表统一分派', () => {
    expect(formatBySpec(null, 'number')).toBe(EMPTY_TEXT)
    expect(formatBySpec(1234.5, 'number')).toBe('1,234.5')
    expect(formatBySpec(1234.5, '#,##0.00')).toBe('1,234.50')
    expect(formatBySpec('2026-12-04T00:00:00', 'date')).toBe('2026-12-04')
    expect(formatBySpec('2026-12-04T00:00:00', 'datetime')).toBe('2026-12-04 00:00:00')
    expect(formatBySpec({ a: 1 }, 'json')).toBe('{"a":1}')
    expect(formatBySpec(90, 'duration_seconds')).toBe('1m 30s')
    expect(formatBySpec('plain', undefined)).toBe('plain')
  })
})